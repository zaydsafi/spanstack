# Data Ecosystem commands for `spanstack data ...` (Milestone 9).
# The parent CLI wires add_data_commands() into main.build_parser().
# spanstack_data is imported lazily so `spanstack --help`/doctor still work
# when the package is missing; data commands then fail with a clear error.
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
from pathlib import Path
from typing import Any

SUPPORTED_INPUTS = ("csv", "tsv", "json", "xlsx", "ods")


def _core() -> Any:
    try:
        import spanstack_data
    except ImportError as exc:
        raise RuntimeError(
            "spanstack-data package is not installed; install the spanstack-data "
            "workspace package to use `spanstack data` commands"
        ) from exc
    return spanstack_data


def _fail(exc: Exception) -> int:
    print(f"error: {exc}", file=sys.stderr)
    return 1


def _sheet_names(workbook: Any) -> list[str]:
    sheets = getattr(workbook, "sheets", None)
    if callable(sheets):
        sheets = sheets()
    if isinstance(sheets, dict):
        return [str(name) for name in sheets]
    names = []
    for sheet in sheets or []:
        names.append(
            str(sheet)
            if isinstance(sheet, str)
            else str(getattr(sheet, "name", getattr(sheet, "title", sheet)))
        )
    return names


def _sheet(workbook: Any, name: str | None) -> Any:
    names = _sheet_names(workbook)
    if not names:
        raise ValueError("workbook has no sheets")
    wanted = name or names[0]
    if wanted not in names:
        raise ValueError(f"sheet not found: {wanted!r} (have: {', '.join(names)})")
    return workbook.sheet(wanted)


def _new_workbook(core: Any, name: str) -> Any:
    for kwargs in ({"name": name}, {"title": name}, {}):
        try:
            return core.Workbook(**kwargs)
        except TypeError:
            continue
    return core.Workbook(name)


def _workbook_from_table(core: Any, table: Any, name: str, sheet_name: str) -> Any:
    workbook = _new_workbook(core, name)
    sheet = workbook.add_sheet(sheet_name[:31]) or workbook.sheet(sheet_name[:31])
    # Manual fill: core Sheet.from_table is a classmethod returning a new sheet.
    for col, column in enumerate(table.columns, start=1):
        sheet.set(f"{_column_name(col)}1", str(getattr(column, "name", column)))
    for row_index, row in enumerate(table.rows, start=2):
        if isinstance(row, dict):
            values = [row.get(str(getattr(c, "name", c))) for c in table.columns]
        else:
            values = list(row)
        for col, value in enumerate(values, start=1):
            if value is not None:
                sheet.set(f"{_column_name(col)}{row_index}", value)
    if callable(getattr(workbook, "recalculate", None)):
        workbook.recalculate()
    return workbook


def _column_name(index: int) -> str:
    letters = ""
    while index > 0:
        index, remainder = divmod(index - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


def _normalize(core: Any, loaded: Any, name: str, sheet_name: str) -> Any:
    if isinstance(loaded, core.Workbook):
        if callable(getattr(loaded, "recalculate", None)):
            loaded.recalculate()
        return loaded
    if isinstance(loaded, core.Table):
        return _workbook_from_table(core, loaded, name, sheet_name)
    if isinstance(loaded, (list, dict)):
        return _workbook_from_table(core, _table_from_records(core, loaded), name, sheet_name)
    raise ValueError(f"unsupported data result: {type(loaded).__name__}")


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


def load_input(path_text: str) -> Any:
    """Load csv/tsv/json/xlsx/ods (or a saved workbook JSON) as a Workbook."""
    core = _core()
    path = Path(path_text).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f"no such file: {path_text}")
    suffix = path.suffix.lower().lstrip(".")
    if suffix not in SUPPORTED_INPUTS:
        raise ValueError(
            f"unsupported file type {suffix or '(none)'}; expected "
            f"one of: {', '.join(SUPPORTED_INPUTS)}"
        )
    stem = path.stem
    if suffix == "xlsx" and callable(getattr(core, "loads_xlsx", None)):
        return _normalize(core, core.loads_xlsx(path.read_bytes()), stem, stem)
    if suffix == "ods" and callable(getattr(core, "loads_ods", None)):
        return _normalize(core, core.loads_ods(path.read_bytes()), stem, stem)
    reader_name = "read_tsv" if suffix == "tsv" else "read_csv"
    if suffix in ("csv", "tsv") and callable(getattr(core, reader_name, None)):
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        delimiter = "\t" if suffix == "tsv" else ","
        for args, kwargs in (
            ((io.StringIO(text),), {"delimiter": delimiter}),
            ((text,), {"delimiter": delimiter}),
            ((io.StringIO(text),), {}),
            ((str(path),), {"delimiter": delimiter}),
            ((str(path),), {}),
        ):
            try:
                return _normalize(core, getattr(core, reader_name)(*args, **kwargs), stem, stem)
            except TypeError:
                continue
    if suffix == "json":
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict) and "workbook" in data and isinstance(data["workbook"], dict):
            data = data["workbook"]  # Studio .spanstack/data wrapper
        if isinstance(data, dict) and "sheets" in data:
            workbook = core.Workbook.from_dict(data)
            if callable(getattr(workbook, "recalculate", None)):
                workbook.recalculate()
            return workbook
        return _normalize(core, data, stem, stem)
    loader = getattr(core, "load_workbook", None)
    if not callable(loader):
        raise RuntimeError(f"spanstack-data cannot load .{suffix} files (no loader)")
    try:
        loaded = loader(str(path))
    except TypeError:
        loaded = loader(path)
    return _normalize(core, loaded, stem, stem)


def _table(workbook: Any, sheet_name: str | None) -> Any:
    sheet = _sheet(workbook, sheet_name)
    if callable(getattr(sheet, "to_table", None)):
        return sheet.to_table()
    raise RuntimeError("spanstack-data sheet cannot be converted to a table")


def _table_parts(table: Any) -> tuple[list[str], list[dict[str, Any]]]:
    if isinstance(table, dict):
        if "columns" in table and "rows" in table:
            columns = [str(getattr(c, "name", c)) for c in table["columns"]]
            rows = [
                row if isinstance(row, dict) else dict(zip(columns, row, strict=False))
                for row in table["rows"]
            ]
            return columns, rows
        return [str(k) for k in table], [dict(table)]
    columns = [str(getattr(c, "name", c)) for c in (getattr(table, "columns", []) or [])]
    raw_rows = getattr(table, "rows", None)
    if raw_rows is None and hasattr(table, "to_records"):
        raw_rows = table.to_records()
    rows = []
    for row in raw_rows or []:
        if isinstance(row, dict):
            rows.append({column: row.get(column) for column in columns} if columns else dict(row))
        else:
            rows.append(dict(zip(columns, row, strict=False)))
    return columns, rows


def print_table(table: Any, limit: int = 50) -> None:
    columns, rows = _table_parts(table)
    if not columns:
        print("(empty table)")
        return
    shown = rows[:limit]
    widths = [
        max(len(column), *(len(_format_cell(row.get(column))) for row in shown), 3)
        for column in columns
    ]
    print(" | ".join(column.ljust(widths[i]) for i, column in enumerate(columns)))
    print("-+-".join("-" * width for width in widths))
    for row in shown:
        print(
            " | ".join(
                _format_cell(row.get(column)).ljust(widths[i]) for i, column in enumerate(columns)
            )
        )
    if len(rows) > limit:
        print(f"... ({len(rows) - limit} more rows; use --limit to show more)")


def _format_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _escape_csv_cell(value: Any) -> Any:
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def _table_csv(table: Any) -> str:
    to_csv = getattr(table, "to_csv", None)
    if callable(to_csv):
        try:
            content = to_csv()
        except TypeError:
            content = None
        if isinstance(content, (str, bytes)):
            text = content.decode() if isinstance(content, bytes) else content
            csv_rows = list(csv.reader(io.StringIO(text)))
            buffer = io.StringIO()
            writer = csv.writer(buffer)
            for csv_row in csv_rows:
                writer.writerow([_escape_csv_cell(cell) for cell in csv_row])
            return buffer.getvalue()
    columns, rows = _table_parts(table)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(columns)
    for row in rows:
        writer.writerow([_escape_csv_cell(row.get(column)) for column in columns])
    return buffer.getvalue()


def _table_markdown(table: Any, title: str = "") -> str:
    columns, rows = _table_parts(table)
    lines = [f"# {title}", ""] if title else []
    if not columns:
        lines.append("(empty table)")
        return "\n".join(lines) + "\n"
    escape = lambda value: _format_cell(value).replace("|", "\\|").replace("\n", " ")  # noqa: E731
    lines.append("| " + " | ".join(escape(column) for column in columns) + " |")
    lines.append("| " + " | ".join("---" for _ in columns) + " |")
    for row in rows:
        lines.append("| " + " | ".join(escape(row.get(column)) for column in columns) + " |")
    return "\n".join(lines) + "\n"


def _chart_spec(core: Any, table: Any, args: argparse.Namespace) -> Any:
    kwargs: dict[str, Any] = {
        "type": args.type,
        "title": args.title or "",
        "data": table,
        "x": args.x,
        "y": args.y,
    }
    if getattr(args, "theme", None):
        kwargs["theme"] = {"spanstack-dark": "dark", "spanstack-light": "light"}.get(
            args.theme, args.theme
        )
    while kwargs:
        try:
            return core.ChartSpec(**kwargs)
        except TypeError as exc:
            match = re.search(r"unexpected keyword argument '(\w+)'", str(exc))
            if match and match.group(1) in kwargs and match.group(1) != "data":
                kwargs.pop(match.group(1))
                continue
            break
    return core.ChartSpec(args.type, table)


def _write_bytes(path_text: str, content: bytes) -> Path:
    path = Path(path_text).expanduser()
    if path.parent and str(path.parent) not in ("", "."):
        path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _save_workbook_bytes(core: Any, workbook: Any, suffix: str) -> bytes:
    dumps = getattr(core, f"dumps_{suffix.lstrip('.')}", None)
    if callable(dumps):
        return bytes(dumps(workbook))
    save = getattr(core, "save_workbook", None)
    if not callable(save):
        raise RuntimeError(f"spanstack-data cannot export {suffix} files")
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / f"workbook{suffix}"
        try:
            save(workbook, str(target))
        except TypeError:
            save(str(target), workbook)
        return target.read_bytes()


# -- commands ------------------------------------------------------------------


def _cmd_import(args: argparse.Namespace) -> int:
    try:
        workbook = load_input(args.file)
        out = args.out or f"{Path(args.file).stem}.workbook.json"
        payload = json.dumps(workbook.to_dict(), ensure_ascii=False, indent=1)
        path = _write_bytes(out, payload.encode())
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        return _fail(exc)
    names = _sheet_names(workbook)
    print(f"Imported {args.file} -> {path}")
    print(f"  sheets: {', '.join(names) or '(none)'}")
    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    try:
        core = _core()
        workbook = load_input(args.input)
        fmt = args.format.lower()
        out = args.out or f"{Path(args.input).stem}.{fmt}"
        if fmt in ("xlsx", "ods"):
            content = _save_workbook_bytes(core, workbook, f".{fmt}")
        elif fmt == "csv":
            content = _table_csv(_table(workbook, args.sheet)).encode()
        elif fmt == "json":
            content = json.dumps(workbook.to_dict(), ensure_ascii=False, indent=1).encode()
        elif fmt == "md":
            content = _table_markdown(
                _table(workbook, args.sheet), title=Path(args.input).stem
            ).encode()
        elif fmt == "html":
            report = core.Report(Path(args.input).stem)
            report.add_table(_table(workbook, args.sheet))
            html = report.render_html()
            content = html.encode() if isinstance(html, str) else bytes(html)
        else:  # argparse choices guard this
            raise ValueError(f"unsupported export format {fmt!r}")
        path = _write_bytes(out, content)
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        return _fail(exc)
    print(f"Exported {args.input} -> {path} ({len(content)} bytes)")
    return 0


def _cmd_describe(args: argparse.Namespace) -> int:
    try:
        table = _table(load_input(args.file), args.sheet)
        print_table(table.describe(), limit=args.limit)
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        return _fail(exc)
    return 0


def _cmd_query(args: argparse.Namespace) -> int:
    try:
        table = _table(load_input(args.file), args.sheet)
        print_table(table.query(args.dsl), limit=args.limit)
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        return _fail(exc)
    return 0


def _cmd_pivot(args: argparse.Namespace) -> int:
    try:
        table = _table(load_input(args.file), args.sheet)
        result = table.pivot(
            index=args.index,
            columns=args.columns,
            values=args.values,
            aggfunc=args.agg,
        )
        print_table(result, limit=args.limit)
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        return _fail(exc)
    return 0


def _cmd_chart(args: argparse.Namespace) -> int:
    try:
        core = _core()
        table = _table(load_input(args.file), args.sheet)
        svg = core.render_chart(_chart_spec(core, table, args))
        content = svg.encode() if isinstance(svg, str) else bytes(svg)
        if args.out:
            path = _write_bytes(args.out, content)
            print(f"Wrote chart {path} ({len(content)} bytes)")
        else:
            sys.stdout.write(content.decode("utf-8", errors="replace"))
            if not content.endswith(b"\n"):
                print()
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        return _fail(exc)
    return 0


def _cmd_report(args: argparse.Namespace) -> int:
    try:
        core = _core()
        workbook = load_input(args.file)
        table = _table(workbook, args.sheet)
        title = args.title or Path(args.file).stem
        report = core.Report(title)
        columns, rows = _table_parts(table)
        kpis: dict[str, Any] = {"Rows": len(rows), "Columns": len(columns)}
        for column in columns:
            numbers: list[float] = [
                float(row[column])
                for row in rows
                if isinstance(row.get(column), (int, float))
                and not isinstance(row.get(column), bool)
            ]
            if numbers:
                kpis[f"Total {column}"] = round(sum(numbers), 2)
                break
        report.add_kpis(kpis)
        report.add_table(table)
        if args.chart_type:
            chart_args = argparse.Namespace(
                type=args.chart_type, title=title, x=args.x, y=args.y, theme=None
            )
            report.add_chart(_chart_spec(core, table, chart_args))
        fmt = args.format.lower()
        out = args.out or f"{re.sub(r'[^A-Za-z0-9-]+', '-', title).strip('-') or 'report'}.{fmt}"
        if fmt == "html":
            html = report.render_html()
            content = html.encode() if isinstance(html, str) else bytes(html)
        elif fmt == "pdf":
            content = bytes(report.render_pdf())
        elif fmt == "xlsx":
            save = getattr(report, "save_xlsx", None)
            if not callable(save):
                raise RuntimeError("report XLSX export unavailable")
            try:
                result = save()
            except TypeError:
                result = None
            if isinstance(result, (bytes, bytearray)):
                content = bytes(result)
            else:
                import tempfile

                with tempfile.TemporaryDirectory() as tmp:
                    target = Path(tmp) / "report.xlsx"
                    save(str(target))
                    content = target.read_bytes()
        else:  # argparse choices guard this
            raise ValueError(f"unsupported report format {fmt!r}")
        path = _write_bytes(out, content)
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        return _fail(exc)
    print(f"Wrote report {path} ({len(content)} bytes)")
    return 0


def _cmd_sheet(args: argparse.Namespace) -> int:
    try:
        workbook = load_input(args.file)
        sheet = _sheet(workbook, args.sheet)
        max_row = int(getattr(sheet, "max_row", 0) or 0)
        max_column = int(getattr(sheet, "max_column", 0) or 0)
        name = args.sheet or _sheet_names(workbook)[0]
        print(f"Sheet {name!r}: {max_row} rows x {max_column} columns")
        if not max_row or not max_column:
            print("(empty sheet)")
            return 0
        rows_shown = min(max_row, args.limit)
        grid: list[list[str]] = []
        for row in range(1, rows_shown + 1):
            line = []
            for column in range(1, max_column + 1):
                ref = f"{_column_name(column)}{row}"
                value = sheet.value(ref) if callable(getattr(sheet, "value", None)) else None
                if args.formulas:
                    cell = sheet.get(ref) if callable(getattr(sheet, "get", None)) else None
                    formula = None
                    if isinstance(cell, dict):
                        formula = cell.get("formula")
                    elif isinstance(cell, str) and cell.startswith("="):
                        formula = cell
                    else:
                        formula = getattr(cell, "formula", None)
                    if formula:
                        value = formula
                line.append(_format_cell(value))
            grid.append(line)
        widths = [
            max(len(_column_name(col + 1)), *(len(grid[r][col]) for r in range(len(grid))), 3)
            for col in range(max_column)
        ]
        header = "    " + " | ".join(
            _column_name(col + 1).ljust(widths[col]) for col in range(max_column)
        )
        print(header)
        for index, line in enumerate(grid, start=1):
            print(
                f"{index:>3} "
                + " | ".join(line[col].ljust(widths[col]) for col in range(max_column))
            )
        if max_row > rows_shown:
            print(f"... ({max_row - rows_shown} more rows; use --limit to show more)")
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        return _fail(exc)
    return 0


def add_data_commands(subparsers: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    data = subparsers.add_parser(
        "data",
        help="Data Ecosystem: spreadsheets, analytics, charts, reports",
        description=(
            "Work with csv/tsv/json/xlsx/ods files and saved workbook JSON "
            "through the spanstack-data engine."
        ),
    )
    sub = data.add_subparsers(dest="data_command")

    import_cmd = sub.add_parser("import", help="Import a file into workbook JSON")
    import_cmd.add_argument("file", help="csv/tsv/json/xlsx/ods file")
    import_cmd.add_argument("--out", help="Workbook JSON path (default <stem>.workbook.json)")
    import_cmd.set_defaults(func=_cmd_import)

    export = sub.add_parser("export", help="Export a workbook/table to another format")
    export.add_argument("input", help="Input csv/tsv/json/xlsx/ods/workbook JSON")
    export.add_argument(
        "--format",
        required=True,
        choices=["xlsx", "csv", "json", "ods", "html", "md"],
        help="Output format",
    )
    export.add_argument("--sheet", help="Sheet name (default first sheet)")
    export.add_argument("--out", help="Output path (default <stem>.<format>)")
    export.set_defaults(func=_cmd_export)

    describe = sub.add_parser("describe", help="Summary statistics for a table")
    describe.add_argument("file")
    describe.add_argument("--sheet")
    describe.add_argument("--limit", type=int, default=50)
    describe.set_defaults(func=_cmd_describe)

    query = sub.add_parser("query", help="Run a query-DSL expression over a table")
    query.add_argument("file")
    query.add_argument("dsl", help='Query DSL, e.g. "revenue > 100" (see docs/data.md)')
    query.add_argument("--sheet")
    query.add_argument("--limit", type=int, default=50)
    query.set_defaults(func=_cmd_query)

    pivot = sub.add_parser("pivot", help="Pivot a table")
    pivot.add_argument("file")
    pivot.add_argument("--index", required=True, help="Row grouping column")
    pivot.add_argument("--columns", required=True, help="Column grouping column")
    pivot.add_argument("--values", required=True, help="Value column to aggregate")
    pivot.add_argument("--agg", default="sum", help="Aggregation (default sum)")
    pivot.add_argument("--sheet")
    pivot.add_argument("--limit", type=int, default=50)
    pivot.set_defaults(func=_cmd_pivot)

    chart = sub.add_parser("chart", help="Render an SVG chart from a table")
    chart.add_argument("file")
    chart.add_argument("--type", default="bar", help="Chart type (default bar)")
    chart.add_argument("--x", help="X/category column")
    chart.add_argument("--y", help="Y/value column")
    chart.add_argument("--title", help="Chart title")
    chart.add_argument("--theme", help="Chart theme (e.g. spanstack-dark, spanstack-light)")
    chart.add_argument("--sheet")
    chart.add_argument("--out", help="SVG output path (default stdout)")
    chart.set_defaults(func=_cmd_chart)

    report = sub.add_parser("report", help="Build an HTML/PDF/XLSX report")
    report.add_argument("file")
    report.add_argument("--title", help="Report title (default file stem)")
    report.add_argument(
        "--format",
        default="html",
        choices=["html", "pdf", "xlsx"],
        help="Report format (default html)",
    )
    report.add_argument("--sheet")
    report.add_argument("--chart-type", help="Also include a chart of this type")
    report.add_argument("--x", help="Chart X/category column")
    report.add_argument("--y", help="Chart Y/value column")
    report.add_argument("--out", help="Output path (default <title>.<format>)")
    report.set_defaults(func=_cmd_report)

    sheet = sub.add_parser("sheet", help="Print a sheet grid")
    sheet.add_argument("file")
    sheet.add_argument("--sheet", help="Sheet name (default first sheet)")
    sheet.add_argument("--formulas", action="store_true", help="Show formulas, not values")
    sheet.add_argument("--limit", type=int, default=50, help="Max rows to print")
    sheet.set_defaults(func=_cmd_sheet)

    def _data_help(_args: argparse.Namespace) -> int:
        data.print_help()
        return 0

    data.set_defaults(func=_data_help)


__all__ = ["add_data_commands", "load_input", "print_table"]
