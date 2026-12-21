"""AdminSite: dashboard, list/search/filter/sort/paginate, CRUD, bulk
actions, permissions, audit hooks and mountable ASGI routes.

Mount on a Spanstack application (``app.router``) or any router with
``add_route``, or serve standalone via :meth:`AdminSite.asgi_app`.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from dataclasses import field as dc_field
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

from spanstack_forms import (
    csrf_field,
    make_csrf_token,
    verify_csrf_token,
)
from spanstack_http import HTMLResponse, RedirectResponse, Request, Response
from spanstack_mvc import ViewEngine
from spanstack_ui import Alert, Button, Card, Nav, Pagination, SafeString, esc, style_tag

from spanstack_admin.audit import AuditEntry, AuditStore
from spanstack_admin.repository import Record, Repository
from spanstack_admin.resource import (
    AdminNotFound,
    AdminPermissionDenied,
    AdminResource,
    PermissionCallback,
)

UserProvider = Callable[[Request], Any]

_VIEWS = ViewEngine(Path(__file__).parent / "views")
AuditCallback = Callable[[AuditEntry], None]


@dataclass
class ListPage:
    resource: AdminResource
    records: list[Record]
    total: int
    page: int
    total_pages: int
    page_size: int
    query: str = ""
    filters: dict[str, str] = dc_field(default_factory=dict)
    ordering: str = ""


@dataclass
class Widget:
    title: str
    value: Any
    href: str | None = None
    detail: str = ""


@dataclass
class DashboardData:
    widgets: list[Widget]
    recent_records: dict[str, list[Record]]
    recent_audit: list[AuditEntry]


def _user_label(user: Any) -> str:
    if user is None:
        return ""
    if isinstance(user, Mapping):
        for key in ("username", "email", "id", "name"):
            if user.get(key) is not None:
                return str(user[key])
        return "user"
    for attr in ("username", "email", "id", "name"):
        value = getattr(user, attr, None)
        if value is not None:
            return str(value)
    return str(user)


def _sort_key(value: Any) -> tuple[int, int, Any]:
    if value is None:
        return (1, 0, "")
    if isinstance(value, bool):
        return (0, 0, Decimal(int(value)))
    if isinstance(value, (int, float, Decimal)):
        return (0, 0, Decimal(str(value)))
    if hasattr(value, "isoformat"):
        return (0, 1, value.isoformat())
    return (0, 2, str(value).lower())


def _matches_filter(value: Any, wanted: str) -> bool:
    if isinstance(value, bool):
        return (
            wanted.lower() in ("true", "1", "yes")
            if value
            else wanted.lower()
            in (
                "false",
                "0",
                "no",
            )
        )
    if value is None:
        return wanted == ""
    return str(value) == wanted


class AdminSite:
    """Registry + views for admin resources.

    Security: with no ``permission`` callback (site- or resource-level)
    every action is allowed — supply one and/or mount behind your auth
    middleware. Set ``csrf_secret`` to require CSRF tokens on POSTs (or use
    spanstack-http's CSRFMiddleware).
    """

    def __init__(
        self,
        title: str = "Spanstack Admin",
        *,
        permission: PermissionCallback | None = None,
        audit_store: AuditStore | None = None,
        audit_callback: AuditCallback | None = None,
        csrf_secret: str | None = None,
        user_provider: UserProvider | None = None,
        prefix: str = "/admin",
    ) -> None:
        self.title = title
        self.permission = permission
        self.audit_store = audit_store
        self.audit_callback = audit_callback
        self.csrf_secret = csrf_secret
        self.user_provider = user_provider
        self.prefix = "/" + prefix.strip("/") if prefix.strip("/") else ""
        self._resources: dict[str, AdminResource] = {}

    # -- registration ------------------------------------------------------ #
    def register(
        self,
        resource: AdminResource | str,
        repository: Repository | None = None,
        **kwargs: Any,
    ) -> AdminResource:
        if isinstance(resource, str):
            if repository is None:
                raise ValueError("repository is required when registering by name")
            resource = AdminResource(resource, repository, **kwargs)
        if resource.name in self._resources:
            raise ValueError(f"duplicate admin resource: {resource.name!r}")
        self._resources[resource.name] = resource
        return resource

    @property
    def resources(self) -> list[AdminResource]:
        return list(self._resources.values())

    def get_resource(self, name: str) -> AdminResource:
        try:
            return self._resources[name]
        except KeyError:
            raise AdminNotFound(f"Unknown resource: {name}") from None

    # -- permissions / audit ----------------------------------------------- #
    def check_permission(
        self,
        user: Any,
        action: str,
        resource: AdminResource,
        record: Record | None = None,
    ) -> bool:
        callback = resource.permissions or self.permission
        if callback is None:
            return True
        return bool(callback(user, action, resource, record))

    def require_permission(
        self,
        user: Any,
        action: str,
        resource: AdminResource,
        record: Record | None = None,
    ) -> None:
        if not self.check_permission(user, action, resource, record):
            self._audit(
                "permission_denied",
                resource,
                record.get(resource.id_field) if record else None,
                user,
                {"action": action},
            )
            raise AdminPermissionDenied(
                f"You do not have permission to {action} {resource.display_label}."
            )

    def _audit(
        self,
        action: str,
        resource: AdminResource,
        record_id: Any,
        user: Any,
        details: dict[str, Any] | None = None,
    ) -> AuditEntry:
        entry = AuditEntry(
            action=action,
            resource=resource.name,
            record_id=record_id,
            user=_user_label(user),
            details=details or {},
        )
        if self.audit_store is not None:
            self.audit_store.append(entry)
        if self.audit_callback is not None:
            self.audit_callback(entry)
        return entry

    # -- dashboard --------------------------------------------------------- #
    def dashboard(self, user: Any = None, *, prefix: str | None = None) -> DashboardData:
        base = self.prefix if prefix is None else prefix
        widgets: list[Widget] = []
        recent: dict[str, list[Record]] = {}
        for resource in self.resources:
            if not self.check_permission(user, "view", resource):
                continue
            records = resource.repository.list()
            widgets.append(
                Widget(
                    title=resource.display_label,
                    value=len(records),
                    href=f"{base}/{resource.name}/",
                    detail=f"{len(records)} record(s)",
                )
            )
            ordered = self._apply_ordering(resource, records, resource.ordering)
            recent[resource.name] = ordered[-5:][::-1] if not resource.ordering else ordered[:5]
        audit = self.audit_store.list(limit=10)[::-1] if self.audit_store else []
        return DashboardData(widgets=widgets, recent_records=recent, recent_audit=audit)

    # -- list query -------------------------------------------------------- #
    def _apply_ordering(
        self,
        resource: AdminResource,
        records: list[Record],
        ordering: Sequence[str],
    ) -> list[Record]:
        ordered = list(records)
        for spec in reversed(list(ordering)):
            descending = spec.startswith("-")
            field_name = spec[1:] if descending else spec

            def sort_key(record: Record, field_name: str = field_name) -> tuple[int, int, Any]:
                return _sort_key(record.get(field_name))

            ordered.sort(key=sort_key, reverse=descending)
        return ordered

    def list_records(
        self,
        name: str,
        params: Mapping[str, str] | None = None,
        *,
        user: Any = None,
    ) -> ListPage:
        resource = self.get_resource(name)
        self.require_permission(user, "view", resource)
        params = dict(params or {})
        records = resource.repository.list()
        query = params.get("q", "").strip()
        if query and resource.search_fields:
            needle = query.lower()
            records = [
                record
                for record in records
                if any(
                    needle in str(record.get(field_name, "")).lower()
                    for field_name in resource.search_fields
                )
            ]
        applied_filters: dict[str, str] = {}
        for spec in resource.filter_specs:
            wanted = params.get(f"filter_{spec.field}", "")
            if wanted != "":
                applied_filters[spec.field] = wanted
                records = [r for r in records if _matches_filter(r.get(spec.field), wanted)]
        ordering_param = params.get("ordering", "").strip()
        allowed = set(resource.list_columns(records)) | {
            item.name for item in resource.all_fields(records)
        }
        if ordering_param and ordering_param.lstrip("-") in allowed:
            ordering: Sequence[str] = (ordering_param,)
        else:
            ordering = resource.ordering
            ordering_param = ordering[0] if ordering else ""
        records = self._apply_ordering(resource, records, ordering)
        try:
            page_size = int(params.get("per_page", "") or resource.page_size)
        except ValueError:
            page_size = resource.page_size
        page_size = max(1, min(page_size, 100))
        total = len(records)
        total_pages = max(1, math.ceil(total / page_size))
        try:
            page = int(params.get("page", "") or 1)
        except ValueError:
            page = 1
        page = max(1, min(page, total_pages))
        start = (page - 1) * page_size
        return ListPage(
            resource=resource,
            records=records[start : start + page_size],
            total=total,
            page=page,
            total_pages=total_pages,
            page_size=page_size,
            query=query,
            filters=applied_filters,
            ordering=ordering_param,
        )

    # -- mutations --------------------------------------------------------- #
    def _cleaned_for_save(
        self,
        resource: AdminResource,
        data: Mapping[str, Any],
        files: Mapping[str, Any] | None,
        existing: Record | None,
    ) -> tuple[dict[str, Any] | None, dict[str, list[str]]]:
        records_hint = [existing] if existing else resource.repository.list()
        form = resource.make_form(records_hint)
        result = form.validate(data, files=files)
        if not result.is_valid:
            return None, result.errors
        values: dict[str, Any] = {}
        for item in form.fields:
            raw = data.get(item.name)
            empty = raw is None or (isinstance(raw, str) and raw.strip() == "")
            if item.type in ("password", "file") and empty and existing is not None:
                continue  # keep existing secret/file on edit
            values[item.name] = result.cleaned_data.get(item.name)
        return values, {}

    def create_record(
        self,
        name: str,
        data: Mapping[str, Any],
        *,
        user: Any = None,
        files: Mapping[str, Any] | None = None,
    ) -> tuple[Record | None, dict[str, list[str]]]:
        resource = self.get_resource(name)
        self.require_permission(user, "add", resource)
        values, errors = self._cleaned_for_save(resource, data, files, None)
        if values is None:
            return None, errors
        record = resource.repository.create(values)
        self._audit(
            "create", resource, record.get(resource.id_field), user, {"fields": sorted(values)}
        )
        return record, {}

    def update_record(
        self,
        name: str,
        record_id: Any,
        data: Mapping[str, Any],
        *,
        user: Any = None,
        files: Mapping[str, Any] | None = None,
    ) -> tuple[Record | None, dict[str, list[str]]]:
        resource = self.get_resource(name)
        existing = resource.repository.get(record_id)
        if existing is None:
            raise AdminNotFound(f"{resource.display_label} {record_id} not found.")
        self.require_permission(user, "change", resource, existing)
        values, errors = self._cleaned_for_save(resource, data, files, existing)
        if values is None:
            return None, errors
        record = resource.repository.update(record_id, values)
        self._audit("update", resource, record_id, user, {"fields": sorted(values)})
        return record, {}

    def delete_record(self, name: str, record_id: Any, *, user: Any = None) -> bool:
        resource = self.get_resource(name)
        existing = resource.repository.get(record_id)
        if existing is None:
            raise AdminNotFound(f"{resource.display_label} {record_id} not found.")
        self.require_permission(user, "delete", resource, existing)
        deleted = resource.repository.delete(record_id)
        if deleted:
            self._audit("delete", resource, record_id, user)
        return deleted

    def run_bulk_action(
        self,
        name: str,
        action_name: str,
        record_ids: Sequence[Any],
        *,
        user: Any = None,
    ) -> tuple[int, str]:
        resource = self.get_resource(name)
        actions = resource.bulk_actions()
        action = actions.get(action_name)
        if action is None:
            raise AdminNotFound(f"Unknown action: {action_name}")
        self.require_permission(user, action.permission, resource)
        records = [
            record
            for record_id in record_ids
            if (record := resource.repository.get(record_id)) is not None
        ]
        if action.handler is None:  # built-in delete_selected
            for record in records:
                resource.repository.delete(record.get(resource.id_field))
            message = f"Deleted {len(records)} record(s)."
        else:
            message = action.handler(resource, records, user) or (
                f"{action.label}: {len(records)} record(s) processed."
            )
        self._audit(
            f"bulk:{action_name}",
            resource,
            None,
            user,
            {"record_ids": [r.get(resource.id_field) for r in records]},
        )
        return len(records), message

    # -- rendering --------------------------------------------------------- #
    def _csrf_token(self) -> str | None:
        return make_csrf_token(self.csrf_secret) if self.csrf_secret else None

    def _page(
        self,
        title: str,
        body: Any,
        *,
        prefix: str,
        user: Any = None,
        message: str | None = None,
    ) -> str:
        links: list[tuple[str, str]] = [("Dashboard", f"{prefix}/")]
        for resource in self.resources:
            if self.check_permission(user, "view", resource):
                links.append((resource.display_label, f"{prefix}/{resource.name}/"))
        alert = Alert(message, variant="success") if message else ""
        # Page shell is a .spans view; nav/alert/body/style are pre-rendered
        # trusted HTML passed raw, title/site_title are escaped by the engine.
        return _VIEWS.render(
            "layout",
            {
                "title": title,
                "site_title": self.title,
                "style": str(style_tag()),
                "nav": str(Nav(self.title, links, brand_href=f"{prefix}/")),
                "alert": str(alert),
                "body": str(body),
            },
        )

    @staticmethod
    def _display_value(value: Any) -> str:
        if value is None:
            return "—"
        if isinstance(value, bool):
            return "Yes" if value else "No"
        return str(value)

    def render_dashboard(
        self, *, user: Any = None, prefix: str | None = None, message: str | None = None
    ) -> str:
        base = self.prefix if prefix is None else prefix
        data = self.dashboard(user, prefix=base)
        cards = []
        for widget in data.widgets:
            link = (
                f'<p><a href="{esc(widget.href)}">View {esc(widget.title)}</a></p>'
                if widget.href
                else ""
            )
            cards.append(
                Card(
                    SafeString(
                        f'<p style="font-size:2rem;margin:0">{esc(widget.value)}</p>'
                        f"<p>{esc(widget.detail)}</p>{link}"
                    ),
                    title=widget.title,
                )
            )
        recent_parts: list[str] = []
        for resource in self.resources:
            records = data.recent_records.get(resource.name)
            if not records:
                continue
            columns = resource.list_columns(records)[:4]
            items = "".join(
                "<li>"
                + " · ".join(esc(self._display_value(record.get(column))) for column in columns)
                + "</li>"
                for record in records
            )
            recent_parts.append(f"<h3>Recent {esc(resource.display_label)}</h3><ul>{items}</ul>")
        audit_part = ""
        if data.recent_audit:
            items = "".join(
                f"<li>{esc(entry.timestamp)} — {esc(entry.action)} "
                f"{esc(entry.resource)} #{esc(entry.record_id)} "
                f"by {esc(entry.user or 'system')}</li>"
                for entry in data.recent_audit
            )
            audit_part = f"<h2>Recent activity</h2><ul>{items}</ul>"
        body = SafeString(
            "<h1>Dashboard</h1>"
            + "".join(str(card) for card in cards)
            + "".join(recent_parts)
            + audit_part
        )
        return self._page("Dashboard", body, prefix=base, user=user, message=message)

    def render_list(
        self,
        page_data: ListPage,
        *,
        user: Any = None,
        prefix: str | None = None,
        message: str | None = None,
    ) -> str:
        base = self.prefix if prefix is None else prefix
        resource = page_data.resource
        all_records = resource.repository.list()
        columns = resource.list_columns(all_records)
        list_url = f"{base}/{resource.name}/"

        def query_url(**overrides: str) -> str:
            params: dict[str, str] = {}
            if page_data.query:
                params["q"] = page_data.query
            for key, value in page_data.filters.items():
                params[f"filter_{key}"] = value
            if page_data.ordering:
                params["ordering"] = page_data.ordering
            params.update({k: v for k, v in overrides.items() if v != ""})
            return f"{list_url}?{urlencode(params)}" if params else list_url

        # Search + filter form (GET).
        filter_controls: list[str] = []
        for spec in resource.filter_specs:
            choices = list(spec.choices) or sorted(
                {str(r.get(spec.field)) for r in all_records if r.get(spec.field) is not None}
            )
            options = ['<option value="">All</option>']
            for choice in choices:
                value = choice[0] if isinstance(choice, (tuple, list)) else choice
                label = choice[1] if isinstance(choice, (tuple, list)) else choice
                selected = " selected" if page_data.filters.get(spec.field) == str(value) else ""
                options.append(f'<option value="{esc(value)}"{selected}>{esc(label)}</option>')
            filter_controls.append(
                f'<label class="ss-label" for="filter-{esc(spec.field)}">'
                f"{esc(spec.display_label)}</label>"
                f'<select class="ss-select" id="filter-{esc(spec.field)}" '
                f'name="filter_{esc(spec.field)}">{"".join(options)}</select>'
            )
        search_form = (
            f'<form method="get" action="{esc(list_url)}">'
            '<label class="ss-label" for="admin-q">Search</label>'
            f'<input class="ss-input" id="admin-q" name="q" '
            f'value="{esc(page_data.query)}">'
            + "".join(filter_controls)
            + str(Button("Filter", type="submit", variant="secondary"))
            + "</form>"
        )

        can_change = self.check_permission(user, "change", resource)
        can_delete = self.check_permission(user, "delete", resource)
        head_cells = ['<th scope="col"><span class="ss-sr-only">Select</span></th>']
        for column in columns:
            if page_data.ordering == column:
                next_ordering, arrow = f"-{column}", " ↑"
            elif page_data.ordering == f"-{column}":
                next_ordering, arrow = column, " ↓"
            else:
                next_ordering, arrow = column, ""
            head_cells.append(
                f'<th scope="col"><a href="{esc(query_url(ordering=next_ordering))}">'
                f"{esc(resource.field_label(column))}{arrow}</a></th>"
            )
        head_cells.append('<th scope="col">Actions</th>')
        rows: list[str] = []
        for record in page_data.records:
            record_id = record.get(resource.id_field)
            cells = [
                (
                    '<td><input type="checkbox" name="selected" '
                    f'value="{esc(record_id)}" '
                    f'aria-label="Select record {esc(record_id)}"></td>'
                )
            ]
            for column in columns:
                cells.append(f"<td>{esc(self._display_value(record.get(column)))}</td>")
            actions = []
            if can_change:
                actions.append(
                    f'<a href="{esc(list_url)}{quote(str(record_id), safe="")}/">Edit</a>'
                )
            if can_delete:
                actions.append(
                    f'<a href="{esc(list_url)}{quote(str(record_id), safe="")}/delete/">Delete</a>'
                )
            cells.append(f"<td>{' · '.join(actions)}</td>")
            rows.append(f"<tr>{''.join(cells)}</tr>")
        if not rows:
            rows.append(f'<tr><td colspan="{len(columns) + 2}">No records.</td></tr>')
        table = (
            '<div class="ss-table-wrap"><table class="ss-table ss-table--striped">'
            f"<thead><tr>{''.join(head_cells)}</tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table></div>"
        )
        bulk_options = "".join(
            f'<option value="{esc(action.name)}">{esc(action.label)}</option>'
            for action in resource.bulk_actions().values()
            if self.check_permission(user, action.permission, resource)
        )
        csrf = csrf_field(self._csrf_token() or "") if self.csrf_secret else ""
        bulk_form = (
            f'<form method="post" action="{esc(list_url)}bulk/">{csrf}'
            '<label class="ss-label" for="bulk-action">Bulk action</label>'
            f'<select class="ss-select" id="bulk-action" name="action">'
            f"{bulk_options}</select>"
            + table
            + str(Button("Apply", type="submit", variant="secondary"))
            + "</form>"
        )
        pagination = Pagination(
            page_data.page,
            page_data.total_pages,
            url_for=lambda number: query_url(page=str(number)),
        )
        add_button = (
            str(Button(f"Add {resource.display_label}", href=f"{list_url}new/"))
            if self.check_permission(user, "add", resource)
            else ""
        )
        body = SafeString(
            f"<h1>{esc(resource.display_label)}</h1>"
            f"<p>{page_data.total} record(s) · page {page_data.page} of "
            f"{page_data.total_pages}</p>{add_button}{search_form}{bulk_form}"
            f"{pagination}"
        )
        return self._page(resource.display_label, body, prefix=base, user=user, message=message)

    def render_form_page(
        self,
        resource: AdminResource,
        *,
        values: Mapping[str, Any] | None = None,
        errors: Mapping[str, Sequence[str]] | None = None,
        record: Record | None = None,
        user: Any = None,
        prefix: str | None = None,
    ) -> str:
        base = self.prefix if prefix is None else prefix
        is_edit = record is not None
        if record is not None:
            action = f"{base}/{resource.name}/{quote(str(record.get(resource.id_field)), safe='')}/"
        else:
            action = f"{base}/{resource.name}/new/"
        form = resource.make_form([record] if record else None)
        readonly_note = ""
        if record is not None:
            readonly_values = [
                (resource.id_field, record.get(resource.id_field)),
                *[(name, record.get(name)) for name in resource.readonly_fields],
            ]
            items = "".join(
                f"<li>{esc(resource.field_label(name))}: {esc(self._display_value(value))}</li>"
                for name, value in readonly_values
            )
            readonly_note = f"<ul>{items}</ul>"
        heading = f"Edit {resource.display_label}" if is_edit else f"Add {resource.display_label}"
        body = SafeString(
            f"<h1>{esc(heading)}</h1>{readonly_note}"
            + str(
                form.render(
                    values or (record or {}),
                    errors=errors,
                    action=action,
                    csrf_token=self._csrf_token(),
                    submit_label="Save",
                )
            )
            + f'<p><a href="{esc(base)}/{esc(resource.name)}/">Back to list</a></p>'
        )
        return self._page(heading, body, prefix=base, user=user)

    def render_delete_page(
        self,
        resource: AdminResource,
        record: Record,
        *,
        user: Any = None,
        prefix: str | None = None,
    ) -> str:
        base = self.prefix if prefix is None else prefix
        record_id = record.get(resource.id_field)
        summary = "".join(
            f"<li>{esc(resource.field_label(key))}: {esc(self._display_value(value))}</li>"
            for key, value in record.items()
        )
        csrf = csrf_field(self._csrf_token() or "") if self.csrf_secret else ""
        body = SafeString(
            f"<h1>Delete {esc(resource.display_label)}?</h1><ul>{summary}</ul>"
            f'<form method="post" action="{esc(base)}/{esc(resource.name)}/'
            f'{quote(str(record_id), safe="")}/delete/">{csrf}'
            + str(Button("Confirm delete", type="submit", variant="danger"))
            + "</form>"
            f'<p><a href="{esc(base)}/{esc(resource.name)}/">Cancel</a></p>'
        )
        return self._page("Confirm delete", body, prefix=base, user=user)

    def _error_page(
        self, status: int, message: str, *, prefix: str, user: Any = None
    ) -> HTMLResponse:
        body = SafeString(
            f"<h1>{status}</h1>"
            + str(Alert(message, variant="danger"))
            + f'<p><a href="{esc(prefix)}/">Back to dashboard</a></p>'
        )
        return HTMLResponse(
            self._page(str(status), body, prefix=prefix, user=user),
            status_code=status,
        )

    # -- HTTP dispatch ----------------------------------------------------- #
    def _request_user(self, request: Request) -> Any:
        if self.user_provider is not None:
            return self.user_provider(request)
        if request.state.get("user") is not None:
            return request.state["user"]
        if request.scope.get("user") is not None:
            return request.scope["user"]
        session = request.session or {}
        return session.get("user")

    async def handle(self, request: Request, prefix: str | None = None) -> Response:
        base = self.prefix if prefix is None else "/" + prefix.strip("/")
        user = self._request_user(request)
        path = request.path
        if base and not (path == base or path.startswith(base + "/")):
            return self._error_page(404, "Not found.", prefix=base, user=user)
        relative = path[len(base) :].strip("/")
        segments = [segment for segment in relative.split("/") if segment] if relative else []
        method = request.method.upper()
        try:
            if not segments:
                if method not in ("GET", "HEAD"):
                    return self._error_page(405, "Method not allowed.", prefix=base, user=user)
                return HTMLResponse(
                    self.render_dashboard(
                        user=user, prefix=base, message=request.query_params.get("msg")
                    )
                )
            resource = self.get_resource(segments[0])
            if len(segments) == 1:
                if method not in ("GET", "HEAD"):
                    return self._error_page(405, "Method not allowed.", prefix=base, user=user)
                page_data = self.list_records(resource.name, request.query_params, user=user)
                return HTMLResponse(
                    self.render_list(
                        page_data,
                        user=user,
                        prefix=base,
                        message=request.query_params.get("msg"),
                    )
                )
            return await self._handle_resource(request, base, user, resource, segments[1:], method)
        except AdminPermissionDenied as exc:
            return self._error_page(403, str(exc), prefix=base, user=user)
        except AdminNotFound as exc:
            return self._error_page(404, str(exc), prefix=base, user=user)

    async def _handle_resource(
        self,
        request: Request,
        base: str,
        user: Any,
        resource: AdminResource,
        rest: list[str],
        method: str,
    ) -> Response:
        list_url = f"{base}/{resource.name}/"
        if rest == ["new"]:
            self.require_permission(user, "add", resource)
            if method in ("GET", "HEAD"):
                return HTMLResponse(self.render_form_page(resource, user=user, prefix=base))
            if method == "POST":
                data, files, csrf_ok = await self._form_data(request)
                if not csrf_ok:
                    return self._error_page(403, "Invalid CSRF token.", prefix=base, user=user)
                record, errors = self.create_record(resource.name, data, user=user, files=files)
                if record is None:
                    return HTMLResponse(
                        self.render_form_page(
                            resource, values=data, errors=errors, user=user, prefix=base
                        ),
                        status_code=422,
                    )
                return RedirectResponse(
                    f"{list_url}?{urlencode({'msg': 'Record created.'})}",
                    status_code=303,
                )
        elif rest == ["bulk"]:
            if method != "POST":
                return self._error_page(405, "Method not allowed.", prefix=base, user=user)
            data, _files, csrf_ok = await self._form_data(request)
            if not csrf_ok:
                return self._error_page(403, "Invalid CSRF token.", prefix=base, user=user)
            form_data = await request.form_data()
            selected = form_data.fields_multi.get("selected", [])
            if not selected:
                return RedirectResponse(
                    f"{list_url}?{urlencode({'msg': 'No records selected.'})}",
                    status_code=303,
                )
            _count, message = self.run_bulk_action(
                resource.name, data.get("action", ""), selected, user=user
            )
            return RedirectResponse(f"{list_url}?{urlencode({'msg': message})}", status_code=303)
        elif len(rest) == 1:
            record_id = rest[0]
            record = resource.repository.get(record_id)
            if record is None:
                raise AdminNotFound(f"{resource.display_label} {record_id} not found.")
            self.require_permission(user, "change", resource, record)
            if method in ("GET", "HEAD"):
                return HTMLResponse(
                    self.render_form_page(resource, record=record, user=user, prefix=base)
                )
            if method == "POST":
                data, files, csrf_ok = await self._form_data(request)
                if not csrf_ok:
                    return self._error_page(403, "Invalid CSRF token.", prefix=base, user=user)
                updated, errors = self.update_record(
                    resource.name, record_id, data, user=user, files=files
                )
                if updated is None:
                    return HTMLResponse(
                        self.render_form_page(
                            resource,
                            values=data,
                            errors=errors,
                            record=record,
                            user=user,
                            prefix=base,
                        ),
                        status_code=422,
                    )
                return RedirectResponse(
                    f"{list_url}?{urlencode({'msg': 'Record updated.'})}",
                    status_code=303,
                )
        elif len(rest) == 2 and rest[1] == "delete":
            record_id = rest[0]
            record = resource.repository.get(record_id)
            if record is None:
                raise AdminNotFound(f"{resource.display_label} {record_id} not found.")
            self.require_permission(user, "delete", resource, record)
            if method in ("GET", "HEAD"):
                return HTMLResponse(
                    self.render_delete_page(resource, record, user=user, prefix=base)
                )
            if method == "POST":
                _data, _files, csrf_ok = await self._form_data(request)
                if not csrf_ok:
                    return self._error_page(403, "Invalid CSRF token.", prefix=base, user=user)
                self.delete_record(resource.name, record_id, user=user)
                return RedirectResponse(
                    f"{list_url}?{urlencode({'msg': 'Record deleted.'})}",
                    status_code=303,
                )
        return self._error_page(404, "Not found.", prefix=base, user=user)

    async def _form_data(self, request: Request) -> tuple[dict[str, str], dict[str, Any], bool]:
        form_data = await request.form_data()
        data = form_data.fields
        csrf_ok = True
        if self.csrf_secret:
            csrf_ok = verify_csrf_token(self.csrf_secret, data.get("csrf_token"))
        return data, dict(form_data.files), csrf_ok

    # -- mounting ---------------------------------------------------------- #
    def asgi_app(self, prefix: str | None = None) -> Callable[..., Any]:
        """Standalone ASGI app serving the admin under ``prefix``."""
        base = self.prefix if prefix is None else "/" + prefix.strip("/")

        async def app(scope: dict[str, Any], receive: Any, send: Any) -> None:
            if scope.get("type") == "lifespan":
                while True:
                    message = await receive()
                    if message["type"] == "lifespan.startup":
                        await send({"type": "lifespan.startup.complete"})
                    elif message["type"] == "lifespan.shutdown":
                        await send({"type": "lifespan.shutdown.complete"})
                        return
            if scope.get("type") != "http":
                return
            request = Request(scope, receive)
            response = await self.handle(request, base)
            await response(scope, receive, send)

        return app

    def mount(self, app: Any, prefix: str | None = None) -> AdminSite:
        """Register routes on a Spanstack ``Application`` or ``Router``."""
        base = self.prefix if prefix is None else "/" + prefix.strip("/")
        self.prefix = base
        router = getattr(app, "router", app)
        add_route = getattr(router, "add_route", None)
        if add_route is None:
            raise TypeError("mount target must be an Application or Router with add_route")
        slug = base.strip("/").replace("/", "_") or "root"

        def make_handler() -> Callable[..., Any]:
            async def handler(request: Request) -> Response:
                return await self.handle(request, base)

            return handler

        routes = [
            (base or "/", ("GET", "HEAD"), "dashboard"),
            (f"{base}/{{resource}}", ("GET", "HEAD"), "list"),
            (f"{base}/{{resource}}/new", ("GET", "HEAD", "POST"), "create"),
            (f"{base}/{{resource}}/bulk", ("POST",), "bulk"),
            (f"{base}/{{resource}}/{{record_id}}", ("GET", "HEAD", "POST"), "edit"),
            (
                f"{base}/{{resource}}/{{record_id}}/delete",
                ("GET", "HEAD", "POST"),
                "delete",
            ),
        ]
        for path, methods, kind in routes:
            add_route(path, make_handler(), methods=methods, name=f"admin_{slug}_{kind}")
        return self


def mount_admin(
    app: Any,
    prefix: str = "/admin",
    site: AdminSite | None = None,
    **site_kwargs: Any,
) -> AdminSite:
    """Mount ``site`` (created from ``site_kwargs`` if omitted) on ``app``.

    >>> site = mount_admin(app, prefix="/admin", title="My Admin",
    ...                    permission=lambda user, action, resource, record: bool(user))
    >>> site.register("posts", InMemoryRepository(), list_display=["id", "title"])
    """
    resolved = site if site is not None else AdminSite(prefix=prefix, **site_kwargs)
    return resolved.mount(app, prefix)
