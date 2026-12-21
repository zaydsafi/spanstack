# Studio Data service (Milestone 9): workspace-confined workbook storage
# under ``.spanstack/data/<id>.json`` plus a defensive adapter over the
# ``spanstack_data`` core package.
#
# The core package is imported lazily: Studio must still start when
# ``spanstack-data`` is not installed, in which case every data operation
# raises ``StudioError(..., status=501)`` with a clear message.
#
# Adapter notes (contract in docs/data.md): Workbook/Sheet/Table/
# ChartSpec/Report and the format helpers are used through small
# ``getattr`` shims where the contract allows shape variation (e.g.
# ``sheets`` as property vs method, ``describe()`` returning a Table or
# a dict), so the Studio API stays stable for the web UI and the
# ``@spanstack/data`` JS SDK.
from __future__ import annotations

import csv
import io
import json
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from spanstack_studio.errors import StudioError

MAX_IMPORT_BYTES = 10 * 1024 * 1024  # 10 MiB upload cap
MAX_GRID_ROWS = 500
MAX_GRID_COLUMNS = 100
SUPPORTED_IMPORTS = ("csv", "tsv", "json", "xlsx", "ods")
SUPPORTED_EXPORTS = ("xlsx", "csv", "json", "ods")
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,79}$")
_REF_RE = re.compile(r"^(\$?)([A-Za-z]{1,3})(\$?)(\d{1,7})$")
_NUMBER_RE = re.compile(r"^-?\d+(\.\d+)?([eE][+-]?\d+)?$")


def _core() -> Any:
    """Import spanstack_data or raise a clear 501 (Studio still starts)."""
    try:
        import spanstack_data
    except ImportError as exc:
        raise StudioError(
            "spanstack-data package is not installed; the Data view is unavailable "
            "(install the spanstack-data workspace package)",
            status=501,
        ) from exc
    return spanstack_data


def core_available() -> bool:
    try:
        import spanstack_data  # noqa: F401
    except ImportError:
        return False
    return True


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")
    return (slug or "workbook")[:80].strip("-") or "workbook"


def sanitize_filename(filename: str) -> str:
    """Basename only, no separators/traversal, safe characters."""
    base = str(filename or "upload").replace("\\", "/").rsplit("/", 1)[-1]
    base = base.strip().strip(".") or "upload"
    base = re.sub(r"[^A-Za-z0-9._-]+", "-", base)
    return base[:120]


def column_name(index: int) -> str:
    """1-based column index -> spreadsheet letters (1=A, 27=AA)."""
    letters = ""
    while index > 0:
        index, remainder = divmod(index - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


def column_index(letters: str) -> int:
    value = 0
    for char in letters.upper():
        value = value * 26 + (ord(char) - 64)
    return value


def parse_ref(ref: str) -> tuple[int, int]:
    """'B3' -> (row, column), both 1-based."""
    match = _REF_RE.match(str(ref).strip())
    if not match:
        raise StudioError(f"invalid cell reference: {ref!r}", status=400)
    return int(match.group(4)), column_index(match.group(2))


def make_ref(row: int, column: int) -> str:
    return f"{column_name(column)}{row}"


def json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if hasattr(value, "item"):  # Decimal / numpy-like scalars
        try:
            return json_safe(value.item())
        except Exception:  # noqa: BLE001 - defensive adapter
            pass
    return str(value)


def coerce_cell_value(value: Any) -> Any:
    """UI strings -> typed cell values; '=...' stays a formula."""
    if not isinstance(value, str):
        return value
    text = value.strip()
    if text == "":
        return None
    if text.startswith("="):
        return text
    if text.lower() in ("true", "false"):
        return text.lower() == "true"
    if _NUMBER_RE.match(text) and not re.match(r"^-?0\d", text):
        return float(text) if ("." in text or "e" in text.lower()) else int(text)
    return value


def escape_csv_cell(value: Any) -> Any:
    """Neutralize spreadsheet formula injection in exported CSV text."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


class DataService:
    """Workbook CRUD + analytics/charts/reports for one workspace."""

    def __init__(self, workspace_root: Path | str) -> None:
        self.root = Path(workspace_root).resolve()
        self.storage = self.root / ".spanstack" / "data"

    # -- storage ------------------------------------------------------------
    def _path_for(self, workbook_id: str) -> Path:
        if not _ID_RE.match(str(workbook_id)):
            raise StudioError(f"invalid workbook id: {workbook_id!r}", status=400)
        path = (self.storage / f"{workbook_id}.json").resolve()
        if self.storage.resolve() not in path.parents:
            raise StudioError("workbook path escapes the workspace", status=400)
        return path

    def _unique_id(self, name: str) -> str:
        base = slugify(name)
        candidate = base
        counter = 2
        while self._path_for(candidate).exists():
            candidate = f"{base}-{counter}"
            counter += 1
        return candidate

    def _save(self, meta: dict[str, Any], workbook: Any) -> dict[str, Any]:
        self.storage.mkdir(parents=True, exist_ok=True)
        payload = dict(meta)
        payload["workbook"] = json_safe(workbook.to_dict())
        payload["updated"] = datetime.now(UTC).isoformat()
        self._path_for(meta["id"]).write_text(
            json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        return payload

    def _load_payload(self, workbook_id: str) -> dict[str, Any]:
        path = self._path_for(workbook_id)
        if not path.is_file():
            raise StudioError(f"workbook not found: {workbook_id}", status=404)
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise StudioError(f"stored workbook is unreadable: {exc}", status=500) from exc
        if not isinstance(payload, dict) or "workbook" not in payload:
            raise StudioError("stored workbook has an unexpected shape", status=500)
        return payload

    def _load_workbook(self, workbook_id: str) -> tuple[dict[str, Any], Any]:
        core = _core()
        payload = self._load_payload(workbook_id)
        meta = {k: v for k, v in payload.items() if k != "workbook"}
        try:
            workbook = core.Workbook.from_dict(payload["workbook"])
        except Exception as exc:  # noqa: BLE001 - core boundary
            raise StudioError(f"cannot load workbook: {exc}", status=400) from exc
        self._recalculate(workbook)
        return meta, workbook

    # -- core shape shims -----------------------------------------------------
    @staticmethod
    def _recalculate(workbook: Any) -> None:
        recalculate = getattr(workbook, "recalculate", None)
        if callable(recalculate):
            recalculate()

    @staticmethod
    def _sheet_names(workbook: Any) -> list[str]:
        sheets = getattr(workbook, "sheets", None)
        if callable(sheets):
            sheets = sheets()
        if isinstance(sheets, dict):
            return [str(name) for name in sheets]
        names: list[str] = []
        for sheet in sheets or []:
            if isinstance(sheet, str):
                names.append(sheet)
            else:
                names.append(str(getattr(sheet, "name", getattr(sheet, "title", sheet))))
        if not names:
            names_method = getattr(workbook, "sheet_names", None)
            if callable(names_method):
                names = [str(name) for name in names_method()]
        return names

    def _sheet(self, workbook: Any, name: str | None) -> Any:
        names = self._sheet_names(workbook)
        if not names:
            raise StudioError("workbook has no sheets", status=400)
        wanted = name or names[0]
        if wanted not in names:
            raise StudioError(f"sheet not found: {wanted!r} (have: {', '.join(names)})", status=404)
        sheet = workbook.sheet(wanted)
        if sheet is None:
            raise StudioError(f"sheet not found: {wanted!r}", status=404)
        return sheet

    @staticmethod
    def _new_workbook(core: Any, name: str) -> Any:
        for kwargs in ({"name": name}, {"title": name}, {}):
            try:
                return core.Workbook(**kwargs)
            except TypeError:
                continue
        return core.Workbook(name)

    def _add_sheet(self, core: Any, workbook: Any, name: str) -> Any:
        sheet = workbook.add_sheet(name)
        if sheet is None:
            sheet = workbook.sheet(name)
        return sheet

    def _workbook_from_table(self, core: Any, table: Any, name: str, sheet_name: str) -> Any:
        workbook = self._new_workbook(core, name)
        sheet = self._add_sheet(core, workbook, sheet_name)
        # Manual fill: core Sheet.from_table is a classmethod returning a
        # new sheet, so filling the added sheet directly is the stable path.
        for col, column in enumerate(table.columns, start=1):
            sheet.set(make_ref(1, col), str(getattr(column, "name", column)))
        for row_index, row in enumerate(table.rows, start=2):
            if isinstance(row, dict):
                values = [row.get(str(getattr(c, "name", c))) for c in table.columns]
            else:
                values = list(row)
            for col, value in enumerate(values, start=1):
                if value is not None:
                    sheet.set(make_ref(row_index, col), value)
        self._recalculate(workbook)
        return workbook

    def _normalize_loaded(self, core: Any, loaded: Any, name: str, sheet_name: str) -> Any:
        if isinstance(loaded, core.Workbook):
            self._recalculate(loaded)
            return loaded
        if isinstance(loaded, core.Table):
            return self._workbook_from_table(core, loaded, name, sheet_name)
        if isinstance(loaded, (list, dict)):
            table = self._table_from_records(core, loaded)
            return self._workbook_from_table(core, table, name, sheet_name)
        raise StudioError(f"unsupported import result: {type(loaded).__name__}", status=400)

    @staticmethod
    def _table_from_records(core: Any, data: Any) -> Any:
        if isinstance(data, dict) and "columns" in data and "rows" in data:
            return core.Table(data["columns"], data["rows"])
        records = data if isinstance(data, list) else [data]
        from_records = getattr(core.Table, "from_records", None)
        if callable(from_records):
            return from_records(records)
        columns: list[str] = []
        for record in records:
            if isinstance(record, dict):
                for key in record:
                    if str(key) not in columns:
                        columns.append(str(key))
        return core.Table(columns, [dict(r) if isinstance(r, dict) else {} for r in records])

    # -- listing / import / create / delete ----------------------------------
    def list_workbooks(self) -> list[dict[str, Any]]:
        _core()
        if not self.storage.is_dir():
            return []
        items = []
        for path in sorted(self.storage.glob("*.json")):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(payload, dict) or "workbook" not in payload:
                continue
            meta = {k: v for k, v in payload.items() if k != "workbook"}
            meta.setdefault("id", path.stem)
            items.append(meta)
        return items

    def create_workbook(self, name: str) -> dict[str, Any]:
        core = _core()
        clean = str(name or "Workbook").strip() or "Workbook"
        workbook = self._new_workbook(core, clean)
        if not self._sheet_names(workbook):
            self._add_sheet(core, workbook, "Sheet1")
        meta = {
            "id": self._unique_id(clean),
            "name": clean,
            "source": "created",
            "created": datetime.now(UTC).isoformat(),
        }
        self._save(meta, workbook)
        return self.get_workbook(meta["id"])

    def import_workbook(self, filename: str, content: bytes) -> dict[str, Any]:
        core = _core()
        safe_name = sanitize_filename(filename)
        suffix = Path(safe_name).suffix.lower().lstrip(".")
        if suffix not in SUPPORTED_IMPORTS:
            raise StudioError(
                f"unsupported file type {suffix or '(none)'}; "
                f"expected one of: {', '.join(SUPPORTED_IMPORTS)}",
                status=400,
            )
        if len(content) > MAX_IMPORT_BYTES:
            raise StudioError(
                f"file too large: {len(content)} bytes (limit {MAX_IMPORT_BYTES})", status=413
            )
        if not content:
            raise StudioError("uploaded file is empty", status=400)
        stem = Path(safe_name).stem or "workbook"
        try:
            workbook = self._parse_import(core, suffix, safe_name, content, stem)
        except StudioError:
            raise
        except Exception as exc:  # noqa: BLE001 - core boundary
            raise StudioError(f"cannot import {safe_name}: {exc}", status=400) from exc
        meta = {
            "id": self._unique_id(stem),
            "name": stem,
            "source": safe_name,
            "created": datetime.now(UTC).isoformat(),
        }
        self._save(meta, workbook)
        return self.get_workbook(meta["id"])

    def _parse_import(
        self, core: Any, suffix: str, safe_name: str, content: bytes, stem: str
    ) -> Any:
        sheet_name = (stem or "Sheet1")[:31]
        if suffix == "xlsx":
            loads = getattr(core, "loads_xlsx", None)
            if callable(loads):
                return self._normalize_loaded(core, loads(content), stem, sheet_name)
            return self._load_via_tempfile(core, safe_name, content, stem, sheet_name)
        if suffix == "ods":
            loads_ods = getattr(core, "loads_ods", None)
            if callable(loads_ods):
                return self._normalize_loaded(core, loads_ods(content), stem, sheet_name)
            return self._load_via_tempfile(core, safe_name, content, stem, sheet_name)
        if suffix in ("csv", "tsv"):
            read_csv = getattr(core, "read_tsv", None) if suffix == "tsv" else None
            read_csv = read_csv or getattr(core, "read_csv", None)
            if callable(read_csv):
                loaded = self._call_read_csv(core, read_csv, safe_name, content, suffix)
                return self._normalize_loaded(core, loaded, stem, sheet_name)
            return self._load_via_tempfile(core, safe_name, content, stem, sheet_name)
        # json: workbook dict, {columns, rows}, or a list of records
        try:
            data = json.loads(content.decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise StudioError(f"invalid JSON: {exc}", status=400) from exc
        if isinstance(data, dict) and "sheets" in data:
            workbook = core.Workbook.from_dict(data)
            self._recalculate(workbook)
            return workbook
        read_json = getattr(core, "read_json", None)
        if callable(read_json):
            try:
                loaded = read_json(io.StringIO(content.decode("utf-8-sig")))
                return self._normalize_loaded(core, loaded, stem, sheet_name)
            except Exception:  # noqa: BLE001 - fall back to records parsing
                pass
        table = self._table_from_records(core, data)
        return self._workbook_from_table(core, table, stem, sheet_name)

    def _call_read_csv(
        self, core: Any, read_csv: Any, safe_name: str, content: bytes, suffix: str
    ) -> Any:
        text = content.decode("utf-8-sig", errors="replace")
        delimiter = "\t" if suffix == "tsv" else ","
        attempts: list[tuple[tuple[Any, ...], dict[str, Any]]] = [
            ((io.StringIO(text),), {"delimiter": delimiter}),
            ((text,), {"delimiter": delimiter}),
            ((io.StringIO(text),), {}),
            ((text,), {}),
        ]
        last: Exception | None = None
        for args, kwargs in attempts:
            try:
                return read_csv(*args, **kwargs)
            except TypeError as exc:
                last = exc
        # Path-based signature: write a confined temp file.
        return self._load_via_tempfile(
            core, safe_name, content, Path(safe_name).stem, "Sheet1", via=read_csv, last_error=last
        )

    def _load_via_tempfile(
        self,
        core: Any,
        safe_name: str,
        content: bytes,
        stem: str,
        sheet_name: str,
        via: Any = None,
        last_error: Exception | None = None,
    ) -> Any:
        self.storage.mkdir(parents=True, exist_ok=True)
        suffix = Path(safe_name).suffix or ".dat"
        handle, temp_name = tempfile.mkstemp(prefix=".import-", suffix=suffix, dir=self.storage)
        temp_path = Path(temp_name)
        try:
            with open(handle, "wb") as stream:
                stream.write(content)
            loader = via or getattr(core, "load_workbook", None)
            if not callable(loader):
                raise StudioError(
                    "spanstack-data cannot load this format (no loader available)", status=501
                )
            try:
                loaded = loader(str(temp_path))
            except TypeError:
                loaded = loader(temp_path)
            return self._normalize_loaded(core, loaded, stem, sheet_name)
        except StudioError:
            raise
        except Exception as exc:  # noqa: BLE001 - core boundary
            detail = f"{exc}" + (f" (earlier: {last_error})" if last_error else "")
            raise StudioError(f"cannot import {safe_name}: {detail}", status=400) from exc
        finally:
            temp_path.unlink(missing_ok=True)

    def delete_workbook(self, workbook_id: str) -> dict[str, Any]:
        _core()
        path = self._path_for(workbook_id)
        if not path.is_file():
            raise StudioError(f"workbook not found: {workbook_id}", status=404)
        path.unlink()
        return {"ok": True, "id": workbook_id}

    # -- workbook detail -------------------------------------------------------
    def get_workbook(self, workbook_id: str) -> dict[str, Any]:
        meta, workbook = self._load_workbook(workbook_id)
        return {**meta, **self._workbook_detail(workbook)}

    def _workbook_detail(self, workbook: Any) -> dict[str, Any]:
        stored: dict[str, Any] = {}
        try:
            stored = workbook.to_dict() or {}
        except Exception:  # noqa: BLE001 - defensive adapter
            stored = {}
        stored_sheets = self._stored_sheets(stored)
        sheets = []
        for name in self._sheet_names(workbook):
            sheet = workbook.sheet(name)
            sheets.append(self._sheet_detail(sheet, name, stored_sheets.get(name, {})))
        return {"sheets": sheets}

    @staticmethod
    def _stored_sheets(stored: dict[str, Any]) -> dict[str, dict[str, Any]]:
        raw = stored.get("sheets") if isinstance(stored, dict) else None
        result: dict[str, dict[str, Any]] = {}
        if isinstance(raw, dict):
            for name, data in raw.items():
                if isinstance(data, dict):
                    result[str(name)] = data
        elif isinstance(raw, list):
            for data in raw:
                if isinstance(data, dict) and data.get("name"):
                    result[str(data["name"])] = data
        return result

    def _sheet_detail(self, sheet: Any, name: str, stored: dict[str, Any]) -> dict[str, Any]:
        max_row = int(getattr(sheet, "max_row", 0) or 0)
        max_column = int(getattr(sheet, "max_column", 0) or 0)
        stored_cells = self._stored_cells(stored)
        if stored_cells:  # widen bounds from the serialized form if needed
            for ref in stored_cells:
                try:
                    row, column = parse_ref(ref)
                except StudioError:
                    continue
                max_row = max(max_row, row)
                max_column = max(max_column, column)
        rows_shown = min(max_row, MAX_GRID_ROWS)
        columns_shown = min(max_column, MAX_GRID_COLUMNS)
        cells: dict[str, Any] = {}
        values: list[list[Any]] = []
        for row in range(1, rows_shown + 1):
            line: list[Any] = []
            for column in range(1, columns_shown + 1):
                ref = make_ref(row, column)
                cell = self._cell_detail(sheet, ref, stored_cells.get(ref, {}))
                line.append(cell["value"])
                if cell["value"] is not None or cell["formula"] or cell["style"]:
                    cells[ref] = cell
            values.append(line)
        validation = self._validation_errors(sheet)
        conditional = self._conditional_formats(sheet, stored, cells)
        return {
            "name": name,
            "maxRow": max_row,
            "maxColumn": max_column,
            "truncated": max_row > rows_shown or max_column > columns_shown,
            "cells": cells,
            "values": values,
            "validationErrors": validation,
            "conditionalFormats": conditional,
        }

    @staticmethod
    def _stored_cells(stored: dict[str, Any]) -> dict[str, dict[str, Any]]:
        raw = stored.get("cells") if isinstance(stored, dict) else None
        result: dict[str, dict[str, Any]] = {}
        if isinstance(raw, dict):
            for ref, data in raw.items():
                result[str(ref).upper()] = data if isinstance(data, dict) else {"value": data}
        elif isinstance(raw, list):
            for data in raw:
                if isinstance(data, dict) and (data.get("ref") or data.get("address")):
                    result[str(data.get("ref") or data["address"]).upper()] = data
        return result

    def _cell_detail(self, sheet: Any, ref: str, stored: dict[str, Any]) -> dict[str, Any]:
        value: Any = None
        value_fn = getattr(sheet, "value", None)
        if callable(value_fn):
            try:
                value = value_fn(ref)
            except Exception:  # noqa: BLE001 - defensive adapter
                value = None
        formula = stored.get("formula")
        style = stored.get("style") or stored.get("styles")
        get_fn = getattr(sheet, "get", None)
        if callable(get_fn):
            try:
                cell = get_fn(ref)
            except Exception:  # noqa: BLE001 - defensive adapter
                cell = None
            if cell is not None:
                if isinstance(cell, dict):
                    formula = formula or cell.get("formula")
                    style = style or cell.get("style") or cell.get("styles")
                    if value is None:
                        value = cell.get("value")
                elif isinstance(cell, str) and cell.startswith("="):
                    formula = formula or cell
                else:
                    formula = formula or getattr(cell, "formula", None)
                    cell_style = getattr(cell, "style", None)
                    if style is None and cell_style is not None:
                        style = (
                            cell_style.to_dict() if hasattr(cell_style, "to_dict") else cell_style
                        )
                    if value is None and hasattr(cell, "computed"):
                        value = cell.computed
        if isinstance(value, str) and value.startswith("=") and not formula:
            formula, value = value, None
        detail: dict[str, Any] = {
            "value": json_safe(value),
            "formula": formula if isinstance(formula, str) else None,
            "style": json_safe(style) if style else None,
        }
        number_format = stored.get("number_format") or stored.get("numberFormat")
        if not number_format and isinstance(style, dict):
            number_format = style.get("number_format") or style.get("numberFormat")
        if number_format:
            detail["numberFormat"] = str(number_format)
        return detail

    @staticmethod
    def _validation_errors(sheet: Any) -> list[dict[str, Any]]:
        validate = getattr(sheet, "validate", None)
        if not callable(validate):
            return []
        try:
            errors = validate() or []
        except Exception:  # noqa: BLE001 - defensive adapter
            return []
        normalized = []
        for error in errors if isinstance(errors, (list, tuple)) else [errors]:
            if isinstance(error, dict):
                normalized.append(
                    {
                        "ref": error.get("ref") or error.get("cell"),
                        "message": str(error.get("message") or error),
                    }
                )
            else:
                normalized.append(
                    {
                        "ref": getattr(error, "ref", getattr(error, "cell", None)),
                        "message": str(getattr(error, "message", error)),
                    }
                )
        return normalized

    def _conditional_formats(
        self, sheet: Any, stored: dict[str, Any], cells: dict[str, Any]
    ) -> list[dict[str, Any]]:
        rules: Any = (
            getattr(sheet, "conditional_formats", None)
            or getattr(sheet, "conditional_formatting", None)
            or stored.get("conditional_formats")
            or stored.get("conditionalFormats")
            or []
        )
        if callable(rules):
            rules = rules()
        normalized: list[dict[str, Any]] = []
        for rule in rules if isinstance(rules, (list, tuple)) else []:
            if isinstance(rule, dict):
                entry = dict(rule)
            elif hasattr(rule, "to_dict"):
                entry = dict(rule.to_dict())
            else:
                entry = {
                    key: getattr(rule, key)
                    for key in ("range", "range_ref", "type", "operator", "value", "style", "ref")
                    if hasattr(rule, key)
                }
            if entry.get("range_ref") and not entry.get("range"):
                entry["range"] = entry["range_ref"]
            entry = json_safe(entry)
            entry["matches"] = self._rule_matches(entry, cells)
            normalized.append(entry)
        # Prefer the core matcher (color scales, formula rules, ...) when
        # present: it knows exactly which cells each rule paints.
        matcher = getattr(sheet, "conditional_formats_for", None)
        if callable(matcher) and normalized:
            for entry in normalized:
                entry["matches"] = []
            for ref in cells:
                try:
                    hits = matcher(ref) or []
                except Exception:  # noqa: BLE001 - defensive adapter
                    continue
                for hit in hits:
                    if not isinstance(hit, dict):
                        continue
                    for entry in normalized:
                        if (
                            entry.get("range_ref") == hit.get("range_ref")
                            and entry.get("operator") == hit.get("operator")
                            and entry.get("value") == hit.get("value")
                        ):
                            entry["matches"].append(ref)
                            if hit.get("style"):
                                entry["style"] = json_safe(hit["style"])
        return normalized

    @staticmethod
    def _rule_matches(rule: dict[str, Any], cells: dict[str, Any]) -> list[str]:
        """Evaluate simple comparison rules so the UI can color cells."""
        range_text = str(rule.get("range") or rule.get("ref") or "")
        operator = str(rule.get("operator") or rule.get("op") or "")
        threshold = rule.get("value", rule.get("threshold"))
        if not range_text or not operator:
            return [str(rule["ref"])] if rule.get("ref") else []
        refs: list[str] = []
        if ":" in range_text:
            start, end = range_text.split(":", 1)
            try:
                row1, col1 = parse_ref(start)
                row2, col2 = parse_ref(end)
            except StudioError:
                return []
            for row in range(min(row1, row2), max(row1, row2) + 1):
                for column in range(min(col1, col2), max(col1, col2) + 1):
                    refs.append(make_ref(row, column))
        else:
            refs = [range_text.upper()]
        matches = []
        for ref in refs:
            value = (cells.get(ref) or {}).get("value")
            if value is None:
                continue
            try:
                hit = (
                    (operator in (">", "gt") and value > threshold)
                    or (operator in ("<", "lt") and value < threshold)
                    or (operator in (">=", "gte") and value >= threshold)
                    or (operator in ("<=", "lte") and value <= threshold)
                    or (operator in ("=", "==", "eq") and value == threshold)
                    or (operator in ("!=", "<>", "ne") and value != threshold)
                    or (operator == "contains" and str(threshold) in str(value))
                )
            except TypeError:
                continue
            if hit:
                matches.append(ref)
        return matches

    # -- mutations -------------------------------------------------------------
    def edit_cell(
        self, workbook_id: str, sheet_name: str | None, ref: str, value: Any
    ) -> dict[str, Any]:
        meta, workbook = self._load_workbook(workbook_id)
        sheet = self._sheet(workbook, sheet_name)
        parse_ref(ref)  # validate
        sheet.set(str(ref).upper(), coerce_cell_value(value))
        self._recalculate(workbook)
        self._save(meta, workbook)
        return self.get_workbook(workbook_id)

    def add_sheet(self, workbook_id: str, name: str) -> dict[str, Any]:
        core = _core()
        meta, workbook = self._load_workbook(workbook_id)
        clean = str(name or "").strip()
        if not clean:
            raise StudioError("sheet name is required", status=400)
        if clean in self._sheet_names(workbook):
            raise StudioError(f"sheet already exists: {clean!r}", status=409)
        self._add_sheet(core, workbook, clean)
        self._save(meta, workbook)
        return self.get_workbook(workbook_id)

    def delete_sheet(self, workbook_id: str, name: str) -> dict[str, Any]:
        meta, workbook = self._load_workbook(workbook_id)
        names = self._sheet_names(workbook)
        if name not in names:
            raise StudioError(f"sheet not found: {name!r}", status=404)
        if len(names) == 1:
            raise StudioError("cannot delete the only sheet in a workbook", status=400)
        removed = False
        for method_name in ("remove_sheet", "delete_sheet", "drop_sheet"):
            method = getattr(workbook, method_name, None)
            if callable(method):
                method(name)
                removed = True
                break
        if not removed:
            sheets = getattr(workbook, "sheets", None)
            if isinstance(sheets, dict) and name in sheets:
                del sheets[name]
                removed = True
            elif isinstance(sheets, list):
                kept = [
                    s for s in sheets if str(getattr(s, "name", getattr(s, "title", s))) != name
                ]
                if len(kept) != len(sheets):
                    sheets[:] = kept
                    removed = True
        if not removed:
            raise StudioError("spanstack-data does not support deleting sheets", status=501)
        self._save(meta, workbook)
        return self.get_workbook(workbook_id)

    def structure(
        self,
        workbook_id: str,
        sheet_name: str | None,
        kind: str,
        action: str,
        index: int,
        count: int = 1,
    ) -> dict[str, Any]:
        """Insert/delete rows or columns (1-based ``index``)."""
        if kind not in ("row", "column"):
            raise StudioError("kind must be 'row' or 'column'", status=400)
        if action not in ("insert", "delete"):
            raise StudioError("action must be 'insert' or 'delete'", status=400)
        index = max(1, int(index))
        count = max(1, min(int(count), 1000))
        meta, workbook = self._load_workbook(workbook_id)
        sheet = self._sheet(workbook, sheet_name)
        method_names = (
            f"{action}_{kind}s",
            f"{action}_{kind}",
            f"{action}{kind.capitalize()}s",
        )
        for method_name in method_names:
            method = getattr(sheet, method_name, None)
            if callable(method):
                try:
                    method(index, count)
                except TypeError:
                    method(index)
                self._recalculate(workbook)
                self._save(meta, workbook)
                return self.get_workbook(workbook_id)
        self._shift_cells(sheet, kind, action, index, count)
        self._recalculate(workbook)
        self._save(meta, workbook)
        return self.get_workbook(workbook_id)

    def _shift_cells(self, sheet: Any, kind: str, action: str, index: int, count: int) -> None:
        """Fallback row/column insert/delete by rewriting raw cells.

        Formulas are moved verbatim (references are not rewritten); the
        core engine's native methods are preferred when present.
        """
        max_row = int(getattr(sheet, "max_row", 0) or 0)
        max_column = int(getattr(sheet, "max_column", 0) or 0)
        raw: dict[tuple[int, int], Any] = {}
        for row in range(1, max_row + 1):
            for column in range(1, max_column + 1):
                detail = self._cell_detail(sheet, make_ref(row, column), {})
                content = detail["formula"] or detail["value"]
                if content is not None:
                    raw[(row, column)] = content
        moved: dict[tuple[int, int], Any] = {}
        for (row, column), content in raw.items():
            position = row if kind == "row" else column
            if action == "insert" and position >= index:
                position += count
            elif action == "delete":
                if index <= position < index + count:
                    continue
                if position >= index + count:
                    position -= count
            key = (position, column) if kind == "row" else (row, position)
            moved[key] = content
        clear_rows = max(max_row, max((r for r, _ in moved), default=0)) + count
        clear_columns = max(max_column, max((c for _, c in moved), default=0)) + count
        for row in range(1, clear_rows + 1):
            for column in range(1, clear_columns + 1):
                sheet.set(make_ref(row, column), None)
        for (row, column), content in moved.items():
            sheet.set(make_ref(row, column), content)

    # -- tables / analytics ------------------------------------------------------
    def _table_for(self, workbook: Any, sheet_name: str | None) -> Any:
        sheet = self._sheet(workbook, sheet_name)
        to_table = getattr(sheet, "to_table", None)
        if callable(to_table):
            return to_table()
        raise StudioError("spanstack-data sheet cannot be converted to a table", status=501)

    @staticmethod
    def table_json(table: Any) -> dict[str, Any]:
        if isinstance(table, dict):
            if "columns" in table and "rows" in table:
                return {
                    "columns": [str(getattr(c, "name", c)) for c in table["columns"]],
                    "rows": json_safe(table["rows"]),
                }
            return {
                "columns": [str(key) for key in table],
                "rows": [json_safe(table)],
            }
        columns = [
            str(getattr(column, "name", column)) for column in (getattr(table, "columns", []) or [])
        ]
        rows = getattr(table, "rows", None)
        if rows is None and hasattr(table, "to_records"):
            rows = table.to_records()
        normalized_rows = []
        for row in rows or []:
            if isinstance(row, dict):
                normalized_rows.append(
                    {column: json_safe(row.get(column)) for column in columns}
                    if columns
                    else json_safe(row)
                )
            else:
                values = list(row)
                normalized_rows.append(
                    {
                        column: json_safe(values[i]) if i < len(values) else None
                        for i, column in enumerate(columns)
                    }
                )
        return {"columns": columns, "rows": normalized_rows}

    def sheet_table(
        self,
        workbook_id: str,
        sheet_name: str | None,
        sort: dict[str, Any] | None = None,
        filter_spec: dict[str, Any] | None = None,
        limit: int | None = None,
    ) -> dict[str, Any]:
        _meta, workbook = self._load_workbook(workbook_id)
        table = self._table_for(workbook, sheet_name)
        try:
            if filter_spec:
                table = self._apply_filter(table, filter_spec)
            if sort and sort.get("column"):
                descending = bool(sort.get("descending") or sort.get("desc"))
                try:
                    table = table.sort(str(sort["column"]), descending=descending)
                except TypeError:
                    table = table.sort(str(sort["column"]), reverse=descending)
            if limit:
                table = table.limit(int(limit))
        except StudioError:
            raise
        except Exception as exc:  # noqa: BLE001 - core boundary
            raise StudioError(f"table operation failed: {exc}", status=400) from exc
        return {"table": self.table_json(table)}

    @staticmethod
    def _apply_filter(table: Any, spec: dict[str, Any]) -> Any:
        column = str(spec.get("column") or "")
        if not column:
            return table
        operator = str(spec.get("op") or spec.get("operator") or "=")
        value = coerce_cell_value(spec.get("value"))
        filter_fn = getattr(table, "filter", None)
        if callable(filter_fn):
            dsl_operator = {"=": "==", "!=": "!=", "<>": "!="}.get(operator, operator)
            expression = f"{column} {dsl_operator} {value!r}"
            for args, kwargs in (
                ((column, operator, value), {}),
                ((column,), {"op": operator, "value": value}),
                ((expression,), {}),
            ):
                try:
                    return filter_fn(*args, **kwargs)
                except TypeError:
                    continue
        raise StudioError("spanstack-data table does not support filtering", status=501)

    def analytics(
        self,
        workbook_id: str,
        sheet_name: str | None,
        operation: str,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        params = params or {}
        _meta, workbook = self._load_workbook(workbook_id)
        table = self._table_for(workbook, sheet_name)
        operation = str(operation or "").lower()
        try:
            if operation == "describe":
                result = table.describe()
            elif operation in ("groupby", "group_by"):
                keys = params.get("keys") or params.get("groupBy") or params.get("by") or []
                if isinstance(keys, str):
                    keys = [part.strip() for part in keys.split(",") if part.strip()]
                aggs = params.get("aggs") or params.get("aggregations") or {}
                result = self._group_by(table, list(keys), aggs)
            elif operation == "pivot":
                result = table.pivot(
                    index=params.get("index"),
                    columns=params.get("columns"),
                    values=params.get("values"),
                    aggfunc=params.get("aggfunc") or params.get("agg") or "sum",
                )
            elif operation == "query":
                dsl = str(params.get("dsl") or params.get("query") or "")
                if not dsl:
                    raise StudioError("query operation needs params.dsl", status=400)
                result = table.query(dsl)
            elif operation in ("sort", "filter", "limit", "select"):
                return self.sheet_table(
                    workbook_id,
                    sheet_name,
                    sort=params if operation == "sort" else None,
                    filter_spec=params if operation == "filter" else None,
                    limit=params.get("limit") if operation == "limit" else None,
                )
            else:
                raise StudioError(
                    f"unknown analytics operation {operation!r}; expected "
                    "describe|groupby|pivot|query",
                    status=400,
                )
        except StudioError:
            raise
        except Exception as exc:  # noqa: BLE001 - core boundary
            raise StudioError(f"analytics {operation} failed: {exc}", status=400) from exc
        return {"operation": operation, "table": self.table_json(result)}

    @staticmethod
    def _group_by(table: Any, keys: list[str], aggs: Any) -> Any:
        if not keys:
            raise StudioError("groupby needs params.keys", status=400)
        candidates: list[Any] = []
        if isinstance(aggs, dict):
            candidates.append(aggs)
            candidates.append({k: [v] for k, v in aggs.items()})
        elif isinstance(aggs, list):
            candidates.append(aggs)
            as_dict = {}
            for item in aggs:
                if isinstance(item, dict) and item.get("column"):
                    as_dict[str(item["column"])] = str(item.get("func") or item.get("agg") or "sum")
            if as_dict:
                candidates.append(as_dict)
        if not candidates:
            candidates.append({})
        last: Exception | None = None
        for candidate in candidates:
            try:
                return table.group_by(keys, candidate)
            except TypeError as exc:
                last = exc
        raise StudioError(f"groupby failed: {last}", status=400)

    # -- charts ------------------------------------------------------------------
    def chart(
        self, workbook_id: str, sheet_name: str | None, spec: dict[str, Any]
    ) -> dict[str, Any]:
        core = _core()
        _meta, workbook = self._load_workbook(workbook_id)
        table = self._table_for(workbook, sheet_name)
        chart_spec = self._chart_spec(core, table, spec or {})
        output_format = str((spec or {}).get("format") or "svg").lower()
        try:
            if output_format == "chartjs":
                fn = getattr(core, "chartjs_config", None)
                if not callable(fn):
                    raise StudioError("Chart.js adapter unavailable", status=501)
                return {"format": "chartjs", "config": json_safe(fn(chart_spec))}
            if output_format == "echarts":
                fn = getattr(core, "echarts_config", None)
                if not callable(fn):
                    raise StudioError("ECharts adapter unavailable", status=501)
                return {"format": "echarts", "config": json_safe(fn(chart_spec))}
            svg = core.render_chart(chart_spec)
        except StudioError:
            raise
        except Exception as exc:  # noqa: BLE001 - core boundary
            raise StudioError(f"chart failed: {exc}", status=400) from exc
        if isinstance(svg, bytes):
            svg = svg.decode("utf-8", errors="replace")
        return {"format": "svg", "svg": str(svg)}

    @staticmethod
    def _chart_spec(core: Any, table: Any, spec: dict[str, Any]) -> Any:
        kwargs: dict[str, Any] = {
            "type": str(spec.get("type") or "bar"),
            "title": str(spec.get("title") or ""),
            "data": table,
            "x": spec.get("x"),
            "y": spec.get("y"),
        }
        for optional in ("theme", "width", "height", "series", "options"):
            if spec.get(optional) is not None:
                kwargs[optional] = spec[optional]
        if isinstance(kwargs.get("theme"), str):
            kwargs["theme"] = {
                "spanstack-dark": "dark",
                "spanstack-light": "light",
            }.get(kwargs["theme"], kwargs["theme"])
        # Drop unknown kwargs progressively so older/newer cores both work.
        while kwargs:
            try:
                return core.ChartSpec(**kwargs)
            except TypeError as exc:
                match = re.search(r"unexpected keyword argument '(\w+)'", str(exc))
                if match and match.group(1) in kwargs and match.group(1) != "data":
                    kwargs.pop(match.group(1))
                    continue
                break
        return core.ChartSpec(kwargs.get("type", "bar"), table)

    # -- reports -------------------------------------------------------------------
    def _build_report(self, workbook: Any, sheet_name: str | None, body: dict[str, Any]) -> Any:
        core = _core()
        title = str(body.get("title") or "Report")
        table = self._table_for(workbook, sheet_name or body.get("sheet"))
        sections = body.get("sections")
        if not isinstance(sections, list) or not sections:
            sections = []
            if body.get("text"):
                sections.append({"type": "text", "text": str(body["text"])})
            if body.get("kpis"):
                sections.append({"type": "kpis", "kpis": body["kpis"]})
            if body.get("includeKpis"):
                sections.append({"type": "kpis", "kpis": self._auto_kpis(table)})
            if body.get("includeTable", True):
                sections.append({"type": "table", "title": body.get("tableTitle") or ""})
            if body.get("includeChart") or body.get("chart"):
                chart_body = body.get("chart") if isinstance(body.get("chart"), dict) else {}
                sections.append({"type": "chart", "spec": chart_body})
        try:
            report = core.Report(title)
        except TypeError:
            report = core.Report(title=title)
        for section in sections:
            if not isinstance(section, dict):
                continue
            kind = str(section.get("type") or "").lower()
            try:
                if kind == "text":
                    report.add_text(str(section.get("text") or ""))
                elif kind == "table":
                    section_table = table
                    if section.get("operation"):
                        result = self.analytics(
                            body["_workbook_id"],
                            sheet_name or body.get("sheet"),
                            str(section["operation"]),
                            section.get("params") or {},
                        )["table"]
                        section_table = core.Table(result["columns"], result["rows"])
                    self._call_maybe_title(report.add_table, section_table, section.get("title"))
                elif kind == "chart":
                    spec = section.get("spec") or section
                    chart_spec = self._chart_spec(core, table, dict(spec))
                    self._call_maybe_title(report.add_chart, chart_spec, section.get("title"))
                elif kind == "kpis":
                    kpis = section.get("kpis") or self._auto_kpis(table)
                    report.add_kpis(kpis)
            except StudioError:
                raise
            except Exception as exc:  # noqa: BLE001 - core boundary
                raise StudioError(f"report section {kind!r} failed: {exc}", status=400) from exc
        return report

    @staticmethod
    def _call_maybe_title(fn: Any, value: Any, title: Any) -> None:
        if title:
            try:
                fn(value, title=str(title))
                return
            except TypeError:
                pass
        fn(value)

    def _auto_kpis(self, table: Any) -> dict[str, Any]:
        data = self.table_json(table)
        kpis: dict[str, Any] = {"Rows": len(data["rows"]), "Columns": len(data["columns"])}
        for column in data["columns"]:
            numbers: list[float] = [
                float(row[column])
                for row in data["rows"]
                if isinstance(row.get(column), (int, float))
                and not isinstance(row.get(column), bool)
            ]
            if numbers:
                kpis[f"Total {column}"] = round(sum(numbers), 2)
                break
        return kpis

    def report_html(
        self, workbook_id: str, sheet_name: str | None, body: dict[str, Any]
    ) -> dict[str, Any]:
        _meta, workbook = self._load_workbook(workbook_id)
        report = self._build_report(workbook, sheet_name, {**body, "_workbook_id": workbook_id})
        try:
            html = report.render_html()
        except Exception as exc:  # noqa: BLE001 - core boundary
            raise StudioError(f"report failed: {exc}", status=400) from exc
        if isinstance(html, bytes):
            html = html.decode("utf-8", errors="replace")
        return {"title": str(body.get("title") or "Report"), "html": str(html)}

    def report_download(
        self,
        workbook_id: str,
        sheet_name: str | None,
        body: dict[str, Any],
        output_format: str,
    ) -> tuple[bytes, str, str]:
        """Return (content, media_type, filename)."""
        _meta, workbook = self._load_workbook(workbook_id)
        report = self._build_report(workbook, sheet_name, {**body, "_workbook_id": workbook_id})
        title = slugify(str(body.get("title") or "report"))
        fmt = output_format.lower()
        try:
            if fmt == "html":
                content = report.render_html()
                return (
                    content.encode() if isinstance(content, str) else bytes(content),
                    "text/html; charset=utf-8",
                    f"{title}.html",
                )
            if fmt == "pdf":
                content = report.render_pdf()
                return bytes(content), "application/pdf", f"{title}.pdf"
            if fmt == "xlsx":
                return (
                    self._report_xlsx(report),
                    ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
                    f"{title}.xlsx",
                )
            if fmt in ("csv", "csv-bundle", "zip"):
                content = report.csv_bundle()
                if isinstance(content, dict):
                    content = self._zip_text_files(content)
                return bytes(content), "application/zip", f"{title}-csv.zip"
        except StudioError:
            raise
        except Exception as exc:  # noqa: BLE001 - core boundary
            raise StudioError(f"report {fmt} failed: {exc}", status=400) from exc
        raise StudioError(
            f"unsupported report format {fmt!r}; expected html|pdf|xlsx|csv", status=400
        )

    def _report_xlsx(self, report: Any) -> bytes:
        save = getattr(report, "save_xlsx", None)
        if not callable(save):
            raise StudioError("report XLSX export unavailable", status=501)
        try:
            content = save()
        except TypeError:
            content = None
        if isinstance(content, (bytes, bytearray)):
            return bytes(content)
        self.storage.mkdir(parents=True, exist_ok=True)
        handle, temp_name = tempfile.mkstemp(prefix=".report-", suffix=".xlsx", dir=self.storage)
        temp_path = Path(temp_name)
        try:
            import os

            os.close(handle)
            save(str(temp_path))
            return temp_path.read_bytes()
        finally:
            temp_path.unlink(missing_ok=True)

    @staticmethod
    def _zip_text_files(files: dict[str, Any]) -> bytes:
        import zipfile

        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, content in files.items():
                safe = sanitize_filename(str(name))
                archive.writestr(
                    safe, content if isinstance(content, (bytes, str)) else str(content)
                )
        return buffer.getvalue()

    # -- export ----------------------------------------------------------------------
    def export_workbook(
        self, workbook_id: str, output_format: str, sheet_name: str | None = None
    ) -> tuple[bytes, str, str]:
        core = _core()
        meta, workbook = self._load_workbook(workbook_id)
        fmt = output_format.lower()
        base = slugify(str(meta.get("name") or workbook_id))
        try:
            if fmt == "xlsx":
                dumps = getattr(core, "dumps_xlsx", None)
                if callable(dumps):
                    content = dumps(workbook)
                else:
                    content = self._save_via_tempfile(core, workbook, ".xlsx")
                return (
                    bytes(content),
                    ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
                    f"{base}.xlsx",
                )
            if fmt == "ods":
                dumps_ods = getattr(core, "dumps_ods", None)
                if callable(dumps_ods):
                    content = dumps_ods(workbook)
                else:
                    content = self._save_via_tempfile(core, workbook, ".ods")
                return (
                    bytes(content),
                    "application/vnd.oasis.opendocument.spreadsheet",
                    (f"{base}.ods"),
                )
            if fmt == "csv":
                table = self._table_for(workbook, sheet_name)
                return self._table_csv(table), "text/csv; charset=utf-8", f"{base}.csv"
            if fmt == "json":
                payload = json.dumps(json_safe(workbook.to_dict()), ensure_ascii=False, indent=1)
                return payload.encode(), "application/json", f"{base}.json"
        except StudioError:
            raise
        except Exception as exc:  # noqa: BLE001 - core boundary
            raise StudioError(f"export {fmt} failed: {exc}", status=400) from exc
        raise StudioError(
            f"unsupported export format {fmt!r}; expected {'|'.join(SUPPORTED_EXPORTS)}",
            status=400,
        )

    def _table_csv(self, table: Any) -> bytes:
        to_csv = getattr(table, "to_csv", None)
        if callable(to_csv):
            try:
                content = to_csv()
                if isinstance(content, str):
                    # Re-escape formula-like cells the core may have kept.
                    return self._escape_csv_text(content).encode()
                if isinstance(content, (bytes, bytearray)):
                    return self._escape_csv_text(bytes(content).decode("utf-8", "replace")).encode()
            except TypeError:
                pass
        data = self.table_json(table)
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(data["columns"])
        for row in data["rows"]:
            writer.writerow([escape_csv_cell(row.get(column)) for column in data["columns"]])
        return buffer.getvalue().encode()

    @staticmethod
    def _escape_csv_text(text: str) -> str:
        rows = list(csv.reader(io.StringIO(text)))
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        for row in rows:
            writer.writerow([escape_csv_cell(cell) for cell in row])
        return buffer.getvalue()

    def _save_via_tempfile(self, core: Any, workbook: Any, suffix: str) -> bytes:
        save = getattr(core, "save_workbook", None)
        if not callable(save):
            raise StudioError(f"spanstack-data cannot export {suffix} files", status=501)
        self.storage.mkdir(parents=True, exist_ok=True)
        handle, temp_name = tempfile.mkstemp(prefix=".export-", suffix=suffix, dir=self.storage)
        temp_path = Path(temp_name)
        try:
            import os

            os.close(handle)
            try:
                save(workbook, str(temp_path))
            except TypeError:
                save(str(temp_path), workbook)
            return temp_path.read_bytes()
        finally:
            temp_path.unlink(missing_ok=True)

    # -- misc ---------------------------------------------------------------------------
    def info(self) -> dict[str, Any]:
        return {
            "available": core_available(),
            "imports": list(SUPPORTED_IMPORTS),
            "exports": list(SUPPORTED_EXPORTS),
            "maxImportBytes": MAX_IMPORT_BYTES,
            "storage": ".spanstack/data",
        }


__all__ = [
    "MAX_IMPORT_BYTES",
    "SUPPORTED_EXPORTS",
    "SUPPORTED_IMPORTS",
    "DataService",
    "coerce_cell_value",
    "column_index",
    "column_name",
    "core_available",
    "escape_csv_cell",
    "json_safe",
    "make_ref",
    "parse_ref",
    "sanitize_filename",
    "slugify",
]
