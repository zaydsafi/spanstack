# Admin panel (brief Part 15): model registry, CRUD, dashboard, exports.
#
# Duck-typed integration points (no imports from sibling enterprise
# modules, so this file works regardless of how they evolve):
#
# * ``app`` -- anything with ``app.router.add_route(path, handler,
#   methods=(...), name=...)`` (spanstack-core ``Application``). Handlers
#   receive the request as the ``request`` argument and path parameters
#   as keyword arguments, matching spanstack-routing's calling convention.
# * ``audit`` -- any object with ``record(actor, action, resource,
#   result=..., details=...)``; recent activity is read from an
#   ``entries`` attribute or a ``query()`` method when present.
# * relation targets -- other :class:`AdminModel` instances registered
#   on the same site under the name given by ``AdminField.relation``.
#
# Responses use spanstack-http response classes when available (always
# the case inside a Spanstack app); minimal local stand-ins keep this
# module importable standalone, since spanstack-enterprise itself is
# stdlib-only with no cross-package dependencies. XLSX export
# optionally uses spanstack-data when importable, else answers 501.
#
# Security notes: every value rendered into HTML is escaped with
# ``html.escape``; CSV/XLSX exports neutralise spreadsheet formula
# injection; settings keys that look secret are masked on read. Mounting
# without ``auth_checker`` allows everyone -- development only.
from __future__ import annotations

import builtins
import csv
import html
import inspect
import io
import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import quote

try:
    from spanstack_http import HTMLResponse, JSONResponse, RedirectResponse, Response
except ImportError:  # standalone use without spanstack-http installed

    class Response:  # type: ignore[no-redef]
        """Minimal stand-in with the spanstack-http Response surface used here."""

        media_type: str | None = None

        def __init__(
            self,
            content: bytes | str = b"",
            status_code: int = 200,
            headers: dict[str, str] | None = None,
        ) -> None:
            self.body = content.encode("utf-8") if isinstance(content, str) else content
            self.status_code = status_code
            self.headers: dict[str, str] = dict(headers or {})
            if self.media_type and "content-type" not in self.headers:
                self.headers["content-type"] = self.media_type

    class HTMLResponse(Response):  # type: ignore[no-redef]
        media_type = "text/html; charset=utf-8"

    class JSONResponse(Response):  # type: ignore[no-redef]
        media_type = "application/json"

        def __init__(
            self,
            data: Any,
            status_code: int = 200,
            headers: dict[str, str] | None = None,
        ) -> None:
            body = json.dumps(data, ensure_ascii=False, default=str)
            super().__init__(body, status_code=status_code, headers=headers)

    class RedirectResponse(Response):  # type: ignore[no-redef]
        def __init__(self, url: str, status_code: int = 307) -> None:
            super().__init__(b"", status_code=status_code, headers={"location": url})


__all__ = [
    "AdminField",
    "AdminModel",
    "AdminSite",
    "AdminValidationError",
]

FIELD_TYPES = ("string", "int", "float", "bool", "date", "text", "relation")
_SECRET_KEY_RE = re.compile(r"(secret|password|passwd|token|api[_-]?key|private)", re.IGNORECASE)
_TRUE_VALUES = {"true", "1", "yes", "on", "y"}
_FALSE_VALUES = {"false", "0", "no", "off", "n", ""}
_BRAND_CSS = """
body{background:#101426;color:#F8FAFC;font-family:Inter,system-ui,sans-serif;margin:0}
header{background:#151a33;border-bottom:2px solid #6366F1;padding:1rem 2rem}
header h1{font-family:'Space Grotesk',sans-serif;margin:0;font-size:1.4rem;color:#F8FAFC}
header h1 span{color:#06B6D4}
nav{margin-top:.5rem} nav a{color:#A5B4FC;margin-right:1rem;text-decoration:none}
nav a:hover{color:#06B6D4}
main{padding:2rem;max-width:1100px;margin:0 auto}
.cards{display:flex;gap:1rem;flex-wrap:wrap}
.card{background:#1a2040;border:1px solid #6366F1;border-radius:10px;
padding:1rem 1.5rem;min-width:140px}
.card .count{font-size:2rem;font-family:'Space Grotesk',sans-serif;color:#8B5CF6}
table{border-collapse:collapse;width:100%;background:#151a33}
th,td{border:1px solid #2a3160;padding:.5rem .75rem;text-align:left}
th{color:#06B6D4}
a{color:#A5B4FC}
input,select,textarea{background:#0b0f1f;color:#F8FAFC;border:1px solid #6366F1;
border-radius:6px;padding:.45rem .6rem;margin:.25rem 0 .9rem;display:block;min-width:260px}
button,input[type=submit]{background:linear-gradient(90deg,#6366F1,#8B5CF6);color:#fff;
border:0;border-radius:6px;padding:.55rem 1.2rem;cursor:pointer;min-width:0}
.error{color:#FCA5A5}.muted{color:#94A3B8}.activity li{margin:.3rem 0}
code{font-family:'JetBrains Mono',monospace;color:#06B6D4}
"""


class AdminValidationError(ValueError):
    """Validation failure carrying per-field error messages."""

    def __init__(self, errors: dict[str, list[str]]) -> None:
        self.errors = errors
        summary = "; ".join(f"{name}: {', '.join(msgs)}" for name, msgs in errors.items())
        super().__init__(f"Validation failed: {summary}")


@dataclass
class AdminField:
    """One editable field of an :class:`AdminModel`.

    ``type`` is one of ``string``, ``int``, ``float``, ``bool``,
    ``date``, ``text`` or ``relation``. A relation field stores the id
    of a record in the model named by ``relation`` (registered on the
    same site); existence is validated when that model is registered.
    ``choices`` may be plain values or ``(value, label)`` pairs.
    """

    name: str
    type: str = "string"
    label: str | None = None
    required: bool = False
    choices: list[Any] | None = None
    relation: str | None = None
    readonly: bool = False

    def __post_init__(self) -> None:
        if self.type not in FIELD_TYPES:
            raise ValueError(f"Unknown field type {self.type!r}; expected one of {FIELD_TYPES}")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", self.name):
            raise ValueError(f"Invalid field name {self.name!r}")

    @property
    def display_label(self) -> str:
        return self.label or self.name.replace("_", " ").title()

    def choice_pairs(self) -> list[tuple[Any, str]]:
        pairs: list[tuple[Any, str]] = []
        for choice in self.choices or []:
            if isinstance(choice, (tuple, list)) and len(choice) == 2:
                pairs.append((choice[0], str(choice[1])))
            else:
                pairs.append((choice, str(choice)))
        return pairs


def _coerce_field(admin_field: AdminField, value: Any) -> Any:
    """Coerce ``value`` to the field type; raise ValueError with a message."""
    kind = admin_field.type
    if kind in ("string", "text"):
        if isinstance(value, (dict, list)):
            raise ValueError("must be text")
        return str(value)
    if kind == "bool":
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)) and value in (0, 1):
            return bool(value)
        text = str(value).strip().lower()
        if text in _TRUE_VALUES:
            return True
        if text in _FALSE_VALUES:
            return False
        raise ValueError("must be true or false")
    if kind == "int":
        if isinstance(value, bool):
            raise ValueError("must be an integer")
        try:
            if isinstance(value, float) and not value.is_integer():
                raise ValueError
            return int(str(value).strip()) if isinstance(value, str) else int(value)
        except (TypeError, ValueError):
            raise ValueError("must be an integer") from None
    if kind == "float":
        if isinstance(value, bool):
            raise ValueError("must be a number")
        try:
            return float(value)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            raise ValueError("must be a number") from None
    if kind == "date":
        if isinstance(value, datetime):
            return value.date().isoformat()
        if isinstance(value, date):
            return value.isoformat()
        try:
            return date.fromisoformat(str(value).strip()).isoformat()
        except ValueError:
            raise ValueError("must be a date (YYYY-MM-DD)") from None
    if kind == "relation":
        if isinstance(value, bool):
            raise ValueError("must be a record id")
        text = str(value).strip()
        return int(text) if re.fullmatch(r"-?\d+", text) else text
    raise ValueError(f"unknown field type {kind!r}")  # pragma: no cover


def _sort_key(value: Any) -> tuple[int, int, float, str]:
    if value is None:
        return (1, 0, 0.0, "")
    if isinstance(value, bool):
        return (0, 0, float(value), "")
    if isinstance(value, (int, float)):
        return (0, 0, float(value), "")
    return (0, 1, 0.0, str(value).lower())


class AdminModel:
    """An in-memory record collection exposed through the admin panel.

    Records are plain dicts with an auto-incremented integer ``id``.
    This is a management/seed store, not a database: data lives in the
    process and is lost on restart. ``ordering`` is a field name, or
    ``"-field"`` for descending, used when ``list(sort=...)`` is absent.
    """

    def __init__(
        self,
        name: str,
        fields: list[AdminField | dict[str, Any] | str],
        records: list[dict[str, Any]] | None = None,
        label: str | None = None,
        search_fields: list[str] | None = None,
        list_display: list[str] | None = None,
        ordering: str | None = None,
    ) -> None:
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", name):
            raise ValueError(f"Invalid model name {name!r}")
        self.name = name
        self.label = label or name.replace("_", " ").replace("-", " ").title()
        self.fields: list[AdminField] = [self._as_field(item) for item in fields]
        self.search_fields = search_fields
        self.list_display = list_display
        self.ordering = ordering
        self.site: AdminSite | None = None
        self._records: list[dict[str, Any]] = []
        self._next_id = 1
        for record in records or []:
            stored = dict(record)
            if stored.get("id") is None:
                stored["id"] = self._next_id
            if isinstance(stored["id"], int) and stored["id"] >= self._next_id:
                self._next_id = stored["id"] + 1
            self._records.append(stored)

    @staticmethod
    def _as_field(item: AdminField | dict[str, Any] | str) -> AdminField:
        if isinstance(item, AdminField):
            return item
        if isinstance(item, str):
            return AdminField(item)
        return AdminField(**item)

    def __len__(self) -> int:
        return len(self._records)

    @property
    def count(self) -> int:
        return len(self._records)

    @property
    def field_map(self) -> dict[str, AdminField]:
        return {admin_field.name: admin_field for admin_field in self.fields}

    def display_fields(self) -> list[str]:
        if self.list_display:
            return list(self.list_display)
        return [admin_field.name for admin_field in self.fields]

    def all_records(self) -> list[dict[str, Any]]:
        return [dict(record) for record in self._records]

    def get(self, record_id: Any) -> dict[str, Any] | None:
        for record in self._records:
            if str(record.get("id")) == str(record_id):
                return dict(record)
        return None

    def list(
        self,
        search: str | None = None,
        filters: dict[str, Any] | None = None,
        sort: str | None = None,
        page: int = 1,
        per_page: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        """Return ``(page_rows, total)`` after search/filter/sort/paging."""
        rows = [dict(record) for record in self._records]
        if search:
            names = self.search_fields or [
                f.name for f in self.fields if f.type in ("string", "text")
            ]
            needle = search.lower()
            rows = [
                row
                for row in rows
                if any(needle in str(row.get(name, "")).lower() for name in names)
            ]
        for key, expected in (filters or {}).items():
            rows = [row for row in rows if str(row.get(key)) == str(expected)]
        ordering = sort or self.ordering
        if ordering:
            descending = ordering.startswith("-")
            field_name = ordering[1:] if descending else ordering
            rows.sort(key=lambda row: _sort_key(row.get(field_name)), reverse=descending)
        total = len(rows)
        page = max(1, int(page))
        per_page = min(200, max(1, int(per_page)))
        start = (page - 1) * per_page
        return rows[start : start + per_page], total

    def _validate(self, data: dict[str, Any], *, partial: bool) -> dict[str, Any]:
        errors: dict[str, list[str]] = {}
        cleaned: dict[str, Any] = {}
        for admin_field in self.fields:
            if admin_field.readonly:
                continue
            present = admin_field.name in data
            value = data.get(admin_field.name)
            empty = value is None or (isinstance(value, str) and value.strip() == "")
            if not present:
                if admin_field.required and not partial:
                    errors.setdefault(admin_field.name, []).append("is required")
                continue
            if empty:
                if admin_field.required:
                    errors.setdefault(admin_field.name, []).append("is required")
                elif admin_field.type == "bool" and isinstance(value, str):
                    cleaned[admin_field.name] = False
                else:
                    cleaned[admin_field.name] = None
                continue
            try:
                coerced = _coerce_field(admin_field, value)
            except ValueError as exc:
                errors.setdefault(admin_field.name, []).append(str(exc))
                continue
            if admin_field.choices:
                allowed = [pair[0] for pair in admin_field.choice_pairs()]
                if coerced not in allowed and str(coerced) not in [str(a) for a in allowed]:
                    errors.setdefault(admin_field.name, []).append(
                        f"must be one of {', '.join(str(a) for a in allowed)}"
                    )
                    continue
                # Normalise to the declared choice value's type.
                for allowed_value in allowed:
                    if str(allowed_value) == str(coerced):
                        coerced = allowed_value
                        break
            if admin_field.type == "relation" and admin_field.relation and self.site is not None:
                target = self.site.models.get(admin_field.relation)
                if target is not None and target.get(coerced) is None:
                    errors.setdefault(admin_field.name, []).append(
                        f"references a missing {admin_field.relation} record"
                    )
                    continue
            cleaned[admin_field.name] = coerced
        if errors:
            raise AdminValidationError(errors)
        return cleaned

    def create(self, data: dict[str, Any]) -> dict[str, Any]:
        """Validate, store and return a new record (auto ``id``)."""
        cleaned = self._validate(dict(data or {}), partial=False)
        record: dict[str, Any] = {"id": self._next_id}
        self._next_id += 1
        for admin_field in self.fields:
            record[admin_field.name] = cleaned.get(admin_field.name)
        self._records.append(record)
        return dict(record)

    def update(self, record_id: Any, data: dict[str, Any]) -> dict[str, Any] | None:
        """Partially update a record; ``None`` when it does not exist."""
        for record in self._records:
            if str(record.get("id")) == str(record_id):
                cleaned = self._validate(dict(data or {}), partial=True)
                record.update(cleaned)
                return dict(record)
        return None

    def delete(self, record_id: Any) -> bool:
        for index, record in enumerate(self._records):
            if str(record.get("id")) == str(record_id):
                del self._records[index]
                return True
        return False

    def bulk_delete(self, ids: builtins.list[Any]) -> int:
        """Delete every id that exists; return how many were removed."""
        wanted = {str(item) for item in ids or []}
        before = len(self._records)
        self._records = [r for r in self._records if str(r.get("id")) not in wanted]
        return before - len(self._records)

    def relation_options(self, admin_field: AdminField) -> builtins.list[tuple[Any, str]]:
        """``(id, label)`` options for a relation field's target model."""
        if self.site is None or not admin_field.relation:
            return []
        target = self.site.models.get(admin_field.relation)
        if target is None:
            return []
        options: list[tuple[Any, str]] = []
        for record in target.all_records():
            label = next(
                (
                    str(record[key])
                    for key in ("name", "title", "label", "email", "username")
                    if record.get(key)
                ),
                str(record.get("id")),
            )
            options.append((record.get("id"), label))
        return options

    def record_label(self, record: dict[str, Any]) -> str:
        for key in ("name", "title", "label", "email", "username"):
            if record.get(key):
                return str(record[key])
        return f"{self.label} #{record.get('id')}"


def _esc(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _masked_settings(settings: dict[str, Any]) -> dict[str, Any]:
    return {
        key: ("********" if _SECRET_KEY_RE.search(str(key)) and value else value)
        for key, value in settings.items()
    }


def _normalize_activity(entry: Any) -> dict[str, Any]:
    if isinstance(entry, dict):
        keys = ("actor", "action", "resource", "result", "timestamp", "details")
        normalized = {key: entry[key] for key in keys if key in entry}
        return normalized or {"action": str(entry)}
    normalized = {}
    for key in ("actor", "action", "resource", "result", "timestamp", "details"):
        value = getattr(entry, key, None)
        if value is not None:
            normalized[key] = value
    return normalized or {"action": str(entry)}


class AdminSite:
    """Registry + mounted routes for the admin panel.

    ``audit`` is duck-typed (see module docstring). ``settings`` is a
    plain dict editable through the settings screen; do not store real
    secrets in it -- secret-looking keys are masked on read, but the
    values still live in process memory.
    """

    def __init__(
        self,
        title: str = "Spanstack Admin",
        audit: Any = None,
        settings: dict[str, Any] | None = None,
    ) -> None:
        self.title = title
        self.audit = audit
        self.settings: dict[str, Any] = dict(settings or {})
        self.models: dict[str, AdminModel] = {}
        self.activity: list[dict[str, Any]] = []
        self.prefix = "/admin"

    def register(self, model: AdminModel) -> AdminModel:
        model.site = self
        self.models[model.name] = model
        return model

    # -- activity / audit --------------------------------------------------
    def _record(
        self,
        actor: str,
        action: str,
        resource: str,
        *,
        result: str = "success",
        details: dict[str, Any] | None = None,
    ) -> None:
        entry: dict[str, Any] = {
            "actor": actor,
            "action": action,
            "resource": resource,
            "result": result,
            "timestamp": datetime.now(UTC).isoformat(),
            "details": details or {},
        }
        self.activity.append(entry)
        if self.audit is not None and hasattr(self.audit, "record"):
            try:
                self.audit.record(actor, action, resource, result=result, details=details or {})
            except TypeError:
                try:
                    self.audit.record(actor, action, resource)
                except Exception as exc:  # noqa: BLE001 - audit must not break admin
                    entry["details"] = {**entry["details"], "audit_error": str(exc)}
            except Exception as exc:  # noqa: BLE001 - audit must not break admin
                entry["details"] = {**entry["details"], "audit_error": str(exc)}

    def recent_activity(self, limit: int = 20) -> list[dict[str, Any]]:
        entries: Any = None
        if self.audit is not None:
            raw_entries = getattr(self.audit, "entries", None)
            if isinstance(raw_entries, (list, tuple)):
                entries = list(raw_entries)
            elif callable(getattr(self.audit, "query", None)):
                try:
                    entries = self.audit.query(limit=limit)
                except TypeError:
                    try:
                        entries = self.audit.query()
                    except Exception:  # noqa: BLE001 - fall back to site activity
                        entries = None
                except Exception:  # noqa: BLE001 - fall back to site activity
                    entries = None
        if entries:
            normalized = [_normalize_activity(entry) for entry in entries]
            return normalized[-limit:][::-1]
        return list(reversed(self.activity[-limit:]))

    def dashboard_data(self) -> dict[str, Any]:
        counts = {name: model.count for name, model in self.models.items()}
        return {
            "title": self.title,
            "counts": counts,
            "total_records": sum(counts.values()),
            "models": [
                {"name": model.name, "label": model.label, "count": model.count}
                for model in self.models.values()
            ],
            "recent_activity": self.recent_activity(),
            "settings": _masked_settings(self.settings),
        }

    # -- HTML rendering ------------------------------------------------------
    def _page(self, heading: str, body: str) -> str:
        prefix = self.prefix
        nav = [f'<a href="{_esc(prefix)}">Dashboard</a>']
        for model in self.models.values():
            nav.append(f'<a href="{_esc(prefix)}/{quote(model.name)}">{_esc(model.label)}</a>')
        for special in ("users", "roles", "tenants", "settings"):
            if special not in self.models:
                nav.append(f'<a href="{_esc(prefix)}/{special}">{special.title()}</a>')
        title = _esc(self.title)
        return (
            '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
            f"<title>{_esc(heading)} — {title}</title><style>{_BRAND_CSS}</style></head>"
            f"<body><header><h1>{title} <span>◆</span></h1>"
            f"<nav>{''.join(nav)}</nav></header><main>{body}</main></body></html>"
        )

    def _dashboard_html(self) -> str:
        data = self.dashboard_data()
        counts: dict[str, int] = data["counts"]
        cards = (
            "".join(
                f'<div class="card"><div class="count">{count}</div>'
                f'<div><a href="{_esc(self.prefix)}/{quote(name)}">'
                f"{_esc(self.models[name].label)}</a></div></div>"
                for name, count in counts.items()
            )
            or '<p class="muted">No models registered yet.</p>'
        )
        chart = self._counts_chart(counts)
        activity_items = (
            "".join(
                "<li>"
                f"<code>{_esc(item.get('timestamp', ''))}</code> "
                f"{_esc(item.get('actor', ''))} {_esc(item.get('action', ''))} "
                f"{_esc(item.get('resource', ''))} "
                f'<span class="muted">({_esc(item.get("result", ""))})</span></li>'
                for item in data["recent_activity"]
            )
            or '<li class="muted">No activity yet.</li>'
        )
        body = (
            f'<h2>Dashboard</h2><div class="cards">{cards}</div>'
            f"<h3>Records by model</h3>{chart}"
            f'<h3>Recent activity</h3><ul class="activity">{activity_items}</ul>'
        )
        return self._page("Dashboard", body)

    @staticmethod
    def _counts_chart(counts: dict[str, int]) -> str:
        if not counts:
            return '<p class="muted">Nothing to chart.</p>'
        colors = ("#6366F1", "#8B5CF6", "#06B6D4")
        maximum = max(counts.values()) or 1
        bar_width, gap, height = 64, 24, 160
        width = len(counts) * (bar_width + gap) + gap
        parts = [
            f'<svg width="{width}" height="{height + 40}" role="img" '
            'aria-label="Record counts by model">'
        ]
        for index, (name, count) in enumerate(counts.items()):
            bar_height = max(2, int(height * count / maximum))
            x = gap + index * (bar_width + gap)
            y = height - bar_height
            color = colors[index % len(colors)]
            parts.append(
                f'<rect x="{x}" y="{y}" width="{bar_width}" height="{bar_height}" '
                f'fill="{color}" rx="4"></rect>'
                f'<text x="{x + bar_width // 2}" y="{y - 6}" fill="#F8FAFC" '
                f'text-anchor="middle">{count}</text>'
                f'<text x="{x + bar_width // 2}" y="{height + 20}" fill="#94A3B8" '
                f'text-anchor="middle">{_esc(name)}</text>'
            )
        parts.append("</svg>")
        return "".join(parts)

    def _list_html(
        self,
        model: AdminModel,
        rows: list[dict[str, Any]],
        total: int,
        page: int,
        pages: int,
        search: str,
    ) -> str:
        prefix = f"{self.prefix}/{quote(model.name)}"
        columns = ["id", *model.display_fields()]
        head = "".join(f"<th>{_esc(column)}</th>" for column in columns)
        body_rows = ""
        for row in rows:
            cells = ""
            for column in columns:
                value = _esc(row.get(column))
                if column == "id":
                    cells += f'<td><a href="{prefix}/{quote(str(row.get("id")))}">{value}</a></td>'
                else:
                    cells += f"<td>{value}</td>"
            body_rows += f"<tr>{cells}</tr>"
        if not rows:
            body_rows = f'<tr><td colspan="{len(columns)}" class="muted">No records.</td></tr>'
        pager = ""
        if page > 1:
            pager += f'<a href="{prefix}?page={page - 1}&q={quote(search)}">← Prev</a> '
        pager += f'<span class="muted">Page {page} of {max(pages, 1)} ({total} records)</span> '
        if page < pages:
            pager += f'<a href="{prefix}?page={page + 1}&q={quote(search)}">Next →</a>'
        body = (
            f"<h2>{_esc(model.label)}</h2>"
            f'<form method="get" action="{prefix}">'
            f'<input type="search" name="q" value="{_esc(search)}" placeholder="Search">'
            '<button type="submit">Search</button></form>'
            f'<p><a href="{prefix}/new">+ New {_esc(model.label)}</a> · '
            f'<a href="{prefix}/export.csv">Export CSV</a> · '
            f'<a href="{prefix}/export.xlsx">Export XLSX</a></p>'
            f"<table><thead><tr>{head}</tr></thead><tbody>{body_rows}</tbody></table>"
            f"<p>{pager}</p>"
        )
        return self._page(model.label, body)

    def _form_html(
        self,
        model: AdminModel,
        record: dict[str, Any] | None,
        errors: dict[str, list[str]] | None = None,
    ) -> str:
        errors = errors or {}
        editing = record is not None and record.get("id") is not None
        action = (
            f"{self.prefix}/{quote(model.name)}/{quote(str(record.get('id')))}"
            if editing and record is not None
            else f"{self.prefix}/{quote(model.name)}"
        )
        heading = f"Edit {model.label}" if editing else f"New {model.label}"
        parts = [f"<h2>{_esc(heading)}</h2>", f'<form method="post" action="{_esc(action)}">']
        for admin_field in model.fields:
            value = (record or {}).get(admin_field.name)
            label = _esc(admin_field.display_label)
            required = " required" if admin_field.required else ""
            readonly = " readonly disabled" if admin_field.readonly else ""
            parts.append(f"<label>{label}")
            if admin_field.type == "relation":
                options = ['<option value="">—</option>']
                for option_id, option_label in model.relation_options(admin_field):
                    selected = " selected" if str(option_id) == str(value) else ""
                    options.append(
                        f'<option value="{_esc(option_id)}"{selected}>{_esc(option_label)}</option>'
                    )
                parts.append(
                    f'<select name="{_esc(admin_field.name)}"{required}{readonly}>'
                    f"{''.join(options)}</select>"
                )
            elif admin_field.choices:
                options = ['<option value="">—</option>']
                for choice_value, choice_label in admin_field.choice_pairs():
                    selected = " selected" if str(choice_value) == str(value) else ""
                    options.append(
                        f'<option value="{_esc(choice_value)}"{selected}>'
                        f"{_esc(choice_label)}</option>"
                    )
                parts.append(
                    f'<select name="{_esc(admin_field.name)}"{required}{readonly}>'
                    f"{''.join(options)}</select>"
                )
            elif admin_field.type == "bool":
                checked = " checked" if value else ""
                parts.append(
                    f'<input type="checkbox" name="{_esc(admin_field.name)}" '
                    f'value="true"{checked}{readonly}>'
                )
            elif admin_field.type == "text":
                parts.append(
                    f'<textarea name="{_esc(admin_field.name)}" rows="5"'
                    f"{required}{readonly}>{_esc(value)}</textarea>"
                )
            else:
                input_type = {
                    "int": "number",
                    "float": "number",
                    "date": "date",
                }.get(admin_field.type, "text")
                step = ' step="any"' if admin_field.type == "float" else ""
                parts.append(
                    f'<input type="{input_type}" name="{_esc(admin_field.name)}" '
                    f'value="{_esc(value)}"{step}{required}{readonly}>'
                )
            parts.append("</label>")
            for message in errors.get(admin_field.name, []):
                parts.append(f'<p class="error">{label}: {_esc(message)}</p>')
        parts.append('<button type="submit">Save</button></form>')
        if editing and record is not None:
            delete_action = f"{action}/delete"
            parts.append(
                f'<form method="post" action="{_esc(delete_action)}">'
                '<button type="submit">Delete</button></form>'
            )
        return self._page(heading, "".join(parts))

    # -- request helpers -----------------------------------------------------
    @staticmethod
    def _wants_json(request: Any) -> bool:
        query = getattr(request, "query_params", {}) or {}
        if str(query.get("format", "")).lower() == "json":
            return True
        headers = getattr(request, "headers", None)
        accept = headers.get("accept", "") if headers is not None else ""
        content_type = headers.get("content-type", "") if headers is not None else ""
        if "application/json" in (accept or "") or "application/json" in (content_type or ""):
            return True
        return "/api/" in str(getattr(request, "path", ""))

    @staticmethod
    async def _read_body(request: Any) -> tuple[dict[str, Any], bool]:
        """Return ``(data, is_form)`` from a JSON or form request body."""
        headers = getattr(request, "headers", None)
        content_type = (headers.get("content-type", "") if headers is not None else "") or ""
        if "application/json" in content_type:
            try:
                result = request.json()
                if inspect.isawaitable(result):
                    result = await result
            except Exception:  # noqa: BLE001 - empty/invalid JSON body
                return {}, False
            return (result if isinstance(result, dict) else {}), False
        if "form" in content_type or "multipart" in content_type:
            form_method = getattr(request, "form", None)
            if callable(form_method):
                try:
                    result = form_method()
                    if inspect.isawaitable(result):
                        result = await result
                    return dict(result), True
                except Exception:  # noqa: BLE001 - malformed form body
                    return {}, True
            return {}, True
        # No/unknown content type: try JSON, then form.
        try:
            result = request.json()
            if inspect.isawaitable(result):
                result = await result
            if isinstance(result, dict) and result:
                return result, False
        except Exception:  # noqa: BLE001 - not a JSON body
            pass
        return {}, False

    async def _authorize(
        self, request: Any, auth_checker: Any, required_role: str
    ) -> tuple[str, Response | None]:
        """Return ``(actor, error_response)``; error is None when allowed.

        ``auth_checker(request)`` may be sync or async and return
        ``None``/``False`` (401), ``True`` (allowed), or a user dict /
        object. A user carrying ``roles`` (list or single string) must
        include ``required_role`` or ``"*"`` or the result is 403.
        With no checker everyone is allowed -- development only.
        """
        if auth_checker is None:
            return "admin", None
        result = auth_checker(request)
        if inspect.isawaitable(result):
            result = await result
        if result is None or result is False:
            return "anonymous", self._auth_error(request, 401, "Authentication required")
        if result is True:
            return "admin", None
        roles = result.get("roles") if isinstance(result, dict) else getattr(result, "roles", None)
        if roles is None:
            roles = (
                result.get("role") if isinstance(result, dict) else getattr(result, "role", None)
            )
        if roles is not None:
            role_list = [roles] if isinstance(roles, str) else list(roles)
            if required_role not in role_list and "*" not in role_list:
                return self._actor_name(result), self._auth_error(
                    request, 403, f"Role {required_role!r} required"
                )
        return self._actor_name(result), None

    @staticmethod
    def _actor_name(user: Any) -> str:
        for key in ("username", "name", "email", "id"):
            value = user.get(key) if isinstance(user, dict) else getattr(user, key, None)
            if value:
                return str(value)
        return "admin"

    def _auth_error(self, request: Any, status: int, message: str) -> Response:
        if self._wants_json(request) or str(getattr(request, "method", "GET")).upper() != "GET":
            return JSONResponse(
                {"success": False, "error": {"status": status, "message": message}},
                status_code=status,
            )
        body = (
            f"<h2>{status}</h2><p>{_esc(message)}.</p>"
            '<p class="muted">Please sign in with an account that has '
            "admin access, then reload this page.</p>"
        )
        return HTMLResponse(self._page("Sign in required", body), status_code=status)

    def _not_found(self, request: Any, message: str) -> Response:
        if self._wants_json(request):
            return JSONResponse(
                {"success": False, "error": {"status": 404, "message": message}},
                status_code=404,
            )
        return HTMLResponse(
            self._page("Not found", f"<h2>404</h2><p>{_esc(message)}</p>"),
            status_code=404,
        )

    # -- mounting --------------------------------------------------------------
    def mount(
        self,
        app: Any,
        prefix: str = "/admin",
        auth_checker: Any = None,
        required_role: str = "admin",
    ) -> AdminSite:
        """Register admin routes on ``app.router`` under ``prefix``.

        Without ``auth_checker`` the panel is open to everyone --
        development only; always pass a checker in production.
        """
        self.prefix = "/" + prefix.strip("/") if prefix.strip("/") else ""
        base = self.prefix
        router = getattr(app, "router", app)
        site = self

        async def guard(request: Any) -> tuple[str, Response | None]:
            return await site._authorize(request, auth_checker, required_role)

        def list_payload(
            request: Any, model: AdminModel
        ) -> tuple[list[dict[str, Any]], int, int, int, str]:
            query = getattr(request, "query_params", {}) or {}
            search = str(query.get("q", "") or query.get("search", ""))
            try:
                page = max(1, int(query.get("page", 1)))
            except (TypeError, ValueError):
                page = 1
            try:
                per_page = min(200, max(1, int(query.get("per_page", 20))))
            except (TypeError, ValueError):
                per_page = 20
            field_names = {f.name for f in model.fields} | {"id"}
            filters = {
                key: value
                for key, value in query.items()
                if key in field_names and key not in ("q", "search")
            }
            rows, total = model.list(
                search=search or None,
                filters=filters or None,
                sort=query.get("sort") or None,
                page=page,
                per_page=per_page,
            )
            pages = (total + per_page - 1) // per_page if total else 0
            return rows, total, page, pages, search

        async def render_list(request: Any, model: AdminModel) -> Response:
            rows, total, page, pages, search = list_payload(request, model)
            if site._wants_json(request):
                return JSONResponse({"rows": rows, "total": total, "page": page, "pages": pages})
            return HTMLResponse(site._list_html(model, rows, total, page, pages, search))

        async def dashboard(request: Any) -> Response:
            _, error = await guard(request)
            if error is not None:
                return error
            return HTMLResponse(site._dashboard_html())

        async def dashboard_api(request: Any) -> Response:
            _, error = await guard(request)
            if error is not None:
                return error
            return JSONResponse(site.dashboard_data())

        async def special_list(request: Any, special: str) -> Response:
            _, error = await guard(request)
            if error is not None:
                return error
            model = site.models.get(special)
            if model is not None:
                return await render_list(request, model)
            message = (
                f"No {special!r} model registered. Register an AdminModel "
                f"named {special!r} on the site to manage {special} here."
            )
            if site._wants_json(request):
                return JSONResponse(
                    {"rows": [], "total": 0, "page": 1, "pages": 0, "message": message}
                )
            body = f'<h2>{_esc(special.title())}</h2><p class="muted">{_esc(message)}</p>'
            return HTMLResponse(site._page(special.title(), body))

        async def users_list(request: Any) -> Response:
            return await special_list(request, "users")

        async def roles_list(request: Any) -> Response:
            return await special_list(request, "roles")

        async def tenants_list(request: Any) -> Response:
            return await special_list(request, "tenants")

        async def settings_get(request: Any) -> Response:
            _, error = await guard(request)
            if error is not None:
                return error
            masked = _masked_settings(site.settings)
            if site._wants_json(request):
                return JSONResponse({"settings": masked})
            inputs = (
                "".join(
                    f'<label>{_esc(key)}<input type="text" name="{_esc(key)}" '
                    f'value="{_esc(value)}"></label>'
                    for key, value in masked.items()
                )
                or '<p class="muted">No settings defined yet.</p>'
            )
            body = (
                f'<h2>Settings</h2><form method="post" action="{_esc(base)}/settings">'
                f'{inputs}<button type="submit">Save settings</button></form>'
            )
            return HTMLResponse(site._page("Settings", body))

        async def settings_update(request: Any) -> Response:
            actor, error = await guard(request)
            if error is not None:
                return error
            data, is_form = await site._read_body(request)
            raw_updates = data.get("settings")
            updates: dict[str, Any] = raw_updates if isinstance(raw_updates, dict) else data
            for key, value in dict(updates).items():
                if is_form and key in site.settings:
                    value = _coerce_setting(site.settings[key], value)
                if _SECRET_KEY_RE.search(str(key)) and value == "********":
                    continue  # masked placeholder submitted back: keep stored value
                site.settings[str(key)] = value
            site._record(actor, "settings.update", "settings", details={"keys": list(updates)})
            if is_form and not site._wants_json(request):
                return RedirectResponse(f"{base}/settings", status_code=303)
            return JSONResponse({"settings": _masked_settings(site.settings)})

        async def model_list(request: Any, model: str) -> Response:
            _, error = await guard(request)
            if error is not None:
                return error
            admin_model = site.models.get(model)
            if admin_model is None:
                return site._not_found(request, f"Unknown model {model!r}")
            return await render_list(request, admin_model)

        async def model_new(request: Any, model: str) -> Response:
            _, error = await guard(request)
            if error is not None:
                return error
            admin_model = site.models.get(model)
            if admin_model is None:
                return site._not_found(request, f"Unknown model {model!r}")
            return HTMLResponse(site._form_html(admin_model, None))

        async def model_create(request: Any, model: str) -> Response:
            actor, error = await guard(request)
            if error is not None:
                return error
            admin_model = site.models.get(model)
            if admin_model is None:
                return site._not_found(request, f"Unknown model {model!r}")
            data, is_form = await site._read_body(request)
            try:
                record = admin_model.create(data)
            except AdminValidationError as exc:
                return _validation_response(site, request, admin_model, data, exc, is_form)
            site._record(actor, "create", f"{model}/{record['id']}")
            if is_form and not site._wants_json(request):
                return RedirectResponse(f"{base}/{quote(model)}", status_code=303)
            return JSONResponse(record, status_code=201)

        async def model_detail(request: Any, model: str, id: str) -> Response:
            _, error = await guard(request)
            if error is not None:
                return error
            admin_model = site.models.get(model)
            record = admin_model.get(id) if admin_model is not None else None
            if admin_model is None or record is None:
                return site._not_found(request, f"No {model} record {id!r}")
            if site._wants_json(request):
                return JSONResponse(record)
            return HTMLResponse(site._form_html(admin_model, record))

        async def model_update(request: Any, model: str, id: str) -> Response:
            actor, error = await guard(request)
            if error is not None:
                return error
            admin_model = site.models.get(model)
            if admin_model is None or admin_model.get(id) is None:
                return site._not_found(request, f"No {model} record {id!r}")
            data, is_form = await site._read_body(request)
            try:
                record = admin_model.update(id, data)
            except AdminValidationError as exc:
                merged = {**admin_model.get(id), **data, "id": id}  # type: ignore[dict-item]
                return _validation_response(site, request, admin_model, merged, exc, is_form)
            site._record(actor, "update", f"{model}/{id}")
            if is_form and not site._wants_json(request):
                return RedirectResponse(f"{base}/{quote(model)}", status_code=303)
            return JSONResponse(record)

        async def model_delete(request: Any, model: str, id: str) -> Response:
            actor, error = await guard(request)
            if error is not None:
                return error
            admin_model = site.models.get(model)
            if admin_model is None or not admin_model.delete(id):
                return site._not_found(request, f"No {model} record {id!r}")
            site._record(actor, "delete", f"{model}/{id}")
            _, is_form = await site._read_body(request)
            if is_form and not site._wants_json(request):
                return RedirectResponse(f"{base}/{quote(model)}", status_code=303)
            return JSONResponse({"deleted": True, "id": id})

        async def model_bulk(request: Any, model: str) -> Response:
            actor, error = await guard(request)
            if error is not None:
                return error
            admin_model = site.models.get(model)
            if admin_model is None:
                return site._not_found(request, f"Unknown model {model!r}")
            data, _ = await site._read_body(request)
            action = str(data.get("action", "delete"))
            if action != "delete":
                return JSONResponse(
                    {
                        "success": False,
                        "error": {"status": 400, "message": f"Unsupported bulk action {action!r}"},
                    },
                    status_code=400,
                )
            ids = data.get("ids") or []
            if isinstance(ids, str):
                ids = [item.strip() for item in ids.split(",") if item.strip()]
            deleted = admin_model.bulk_delete(list(ids))
            site._record(actor, "bulk_delete", model, details={"deleted": deleted})
            return JSONResponse({"deleted": deleted})

        async def model_export_csv(request: Any, model: str) -> Response:
            _, error = await guard(request)
            if error is not None:
                return error
            admin_model = site.models.get(model)
            if admin_model is None:
                return site._not_found(request, f"Unknown model {model!r}")
            columns = ["id", *[f.name for f in admin_model.fields]]
            buffer = io.StringIO()
            writer = csv.writer(buffer)
            writer.writerow(columns)
            for record in admin_model.all_records():
                writer.writerow([_csv_safe(record.get(column)) for column in columns])
            return Response(
                buffer.getvalue(),
                headers={
                    "content-type": "text/csv; charset=utf-8",
                    "content-disposition": f'attachment; filename="{model}.csv"',
                },
            )

        async def model_export_xlsx(request: Any, model: str) -> Response:
            _, error = await guard(request)
            if error is not None:
                return error
            admin_model = site.models.get(model)
            if admin_model is None:
                return site._not_found(request, f"Unknown model {model!r}")
            try:
                from spanstack_data import Workbook, dumps_xlsx
            except ImportError:
                return JSONResponse(
                    {
                        "success": False,
                        "error": {
                            "status": 501,
                            "message": "XLSX export requires the optional spanstack-data package; "
                            "use export.csv instead.",
                        },
                    },
                    status_code=501,
                )
            workbook = Workbook()
            sheet_name = re.sub(r"[\[\]:*?/\\]", "_", model)[:31] or "Sheet1"
            sheet = workbook.add_sheet(sheet_name)
            columns = ["id", *[f.name for f in admin_model.fields]]
            for column_index, column in enumerate(columns, start=1):
                sheet.set(f"{_column_letter(column_index)}1", column)
            for row_index, record in enumerate(admin_model.all_records(), start=2):
                for column_index, column in enumerate(columns, start=1):
                    value = record.get(column)
                    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@"):
                        value = "'" + value
                    sheet.set(f"{_column_letter(column_index)}{row_index}", value)
            return Response(
                dumps_xlsx(workbook),
                headers={
                    "content-type": (
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                    ),
                    "content-disposition": f'attachment; filename="{model}.xlsx"',
                },
            )

        # Specific routes first: the router matches in registration order,
        # so /users, /settings, /{model}/new etc. must precede /{model}
        # and /{model}/{id}.
        add = router.add_route
        add(base or "/", dashboard, methods=("GET", "HEAD"), name="admin.dashboard")
        add(
            f"{base}/api/dashboard",
            dashboard_api,
            methods=("GET", "HEAD"),
            name="admin.api.dashboard",
        )
        add(f"{base}/users", users_list, methods=("GET", "HEAD"), name="admin.users")
        add(f"{base}/roles", roles_list, methods=("GET", "HEAD"), name="admin.roles")
        add(f"{base}/tenants", tenants_list, methods=("GET", "HEAD"), name="admin.tenants")
        add(f"{base}/settings", settings_get, methods=("GET", "HEAD"), name="admin.settings")
        add(
            f"{base}/settings",
            settings_update,
            methods=("PUT", "PATCH", "POST"),
            name="admin.settings.update",
        )
        add(f"{base}/{{model}}/new", model_new, methods=("GET", "HEAD"), name="admin.model.new")
        add(
            f"{base}/{{model}}/export.csv",
            model_export_csv,
            methods=("GET", "HEAD"),
            name="admin.model.export_csv",
        )
        add(
            f"{base}/{{model}}/export.xlsx",
            model_export_xlsx,
            methods=("GET", "HEAD"),
            name="admin.model.export_xlsx",
        )
        add(f"{base}/{{model}}/bulk", model_bulk, methods=("POST",), name="admin.model.bulk")
        add(f"{base}/{{model}}", model_list, methods=("GET", "HEAD"), name="admin.model.list")
        add(f"{base}/{{model}}", model_create, methods=("POST",), name="admin.model.create")
        add(
            f"{base}/{{model}}/{{id}}",
            model_detail,
            methods=("GET", "HEAD"),
            name="admin.model.detail",
        )
        add(
            f"{base}/{{model}}/{{id}}",
            model_update,
            methods=("PUT", "PATCH", "POST"),
            name="admin.model.update",
        )
        add(
            f"{base}/{{model}}/{{id}}/delete",
            model_delete,
            methods=("POST",),
            name="admin.model.delete",
        )
        add(
            f"{base}/{{model}}/{{id}}",
            model_delete,
            methods=("DELETE",),
            name="admin.model.destroy",
        )
        return self


def _validation_response(
    site: AdminSite,
    request: Any,
    model: AdminModel,
    data: dict[str, Any],
    exc: AdminValidationError,
    is_form: bool,
) -> Response:
    if is_form and not site._wants_json(request):
        return HTMLResponse(site._form_html(model, data, exc.errors), status_code=422)
    return JSONResponse({"success": False, "errors": exc.errors}, status_code=422)


def _coerce_setting(current: Any, value: Any) -> Any:
    if isinstance(current, bool):
        return str(value).strip().lower() in _TRUE_VALUES
    if isinstance(current, int):
        try:
            return int(str(value))
        except ValueError:
            return value
    if isinstance(current, float):
        try:
            return float(str(value))
        except ValueError:
            return value
    return value


def _csv_safe(value: Any) -> Any:
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def _column_letter(index: int) -> str:
    letters = ""
    while index > 0:
        index, remainder = divmod(index - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters
