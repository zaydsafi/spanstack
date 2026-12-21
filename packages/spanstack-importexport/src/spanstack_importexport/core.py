"""Streaming import/export for CSV, JSON and NDJSON.

Import (CSV/NDJSON are processed row by row, never fully loaded)::

    report = import_csv(
        "people.csv",
        mapping={"Full Name": "name", "E-mail": "email"},
        required_fields=["name", "email"],
        converters={"age": int},
        validator=lambda row: "@" in row["email"] or "bad email",
        chunk_size=500,
        on_chunk=insert_rows,          # called with lists of valid rows
    )
    report.total_rows, report.valid_rows, report.invalid_rows
    for error in report.errors:        # RowError(row_number, messages, row)
        print(error.row_number, error.messages)
    report.write_error_csv("errors.csv")

``dry_run=True`` validates without calling ``on_row``/``on_chunk``.
Row numbers are 1-based positions in the source: CSV line numbers
(header is line 1, first data row is 2), NDJSON line numbers, and
JSON array index + 1.

Export streams to a path or file-like object::

    count = export_csv(rows, "out.csv", mapping={"name": "Full Name"})
    with StreamingExporter("out.ndjson", format="ndjson") as writer:
        for row in rows:               # any iterable, incl. generators
            writer.write_row(row)

Sources may be a path, ``bytes``, a text/binary file-like, an iterable
of lines, an iterable of dicts, or (for ``str``) inline content when it
contains a newline / starts with ``[`` or ``{``. A UTF-8 BOM is
tolerated on input for every format. JSON import loads the whole
document (stdlib ``json`` has no streaming parser); CSV and NDJSON
stream. JSON export streams incrementally.
"""

from __future__ import annotations

import base64
import csv
import io
import json
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import date, datetime, time
from decimal import Decimal
from itertools import chain
from pathlib import Path
from typing import Any
from uuid import UUID

__all__ = [
    "ImportExportError",
    "ImportFormatError",
    "ImportResult",
    "Importer",
    "RowError",
    "StreamingExporter",
    "ValidationError",
    "ValidationReport",
    "export_csv",
    "export_data",
    "export_error_rows",
    "export_json",
    "export_ndjson",
    "import_csv",
    "import_data",
    "import_json",
    "import_ndjson",
    "normalize_format",
]

_FORMAT_ALIASES = {
    "csv": "csv",
    "json": "json",
    "ndjson": "ndjson",
    "jsonl": "ndjson",
    "json-lines": "ndjson",
}


def normalize_format(fmt: str) -> str:
    try:
        return _FORMAT_ALIASES[str(fmt).strip().lower().lstrip(".")]
    except KeyError:
        raise ImportFormatError(
            f"unsupported format {fmt!r}; expected csv, json or ndjson"
        ) from None


class ImportExportError(Exception):
    """Base class for import/export errors."""


class ImportFormatError(ImportExportError, ValueError):
    """The source is not parseable as the requested format at all."""


class ValidationError(ImportExportError, ValueError):
    """Validators may raise this; ``messages`` lists every problem."""

    def __init__(self, messages: str | Iterable[str]) -> None:
        if isinstance(messages, str):
            messages = [messages]
        self.messages = [str(m) for m in messages]
        super().__init__("; ".join(self.messages))


@dataclass
class RowError:
    """One invalid row: where it was, why it failed, and its raw content."""

    row_number: int
    messages: list[str]
    row: Any = None

    @property
    def message(self) -> str:
        return "; ".join(self.messages)

    def to_dict(self) -> dict[str, Any]:
        return {
            "row_number": self.row_number,
            "messages": list(self.messages),
            "row": self.row,
        }


@dataclass
class ValidationReport:
    """Outcome of an import: counts, valid rows and per-row errors."""

    format: str
    total_rows: int = 0
    valid_rows: int = 0
    invalid_rows: int = 0
    imported_rows: int = 0
    skipped_rows: int = 0
    dry_run: bool = False
    truncated: bool = False
    errors: list[RowError] = field(default_factory=list)
    rows: list[dict[str, Any]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.invalid_rows == 0

    @property
    def error_count(self) -> int:
        return sum(len(e.messages) for e in self.errors)

    def summary(self) -> dict[str, Any]:
        return {
            "format": self.format,
            "total_rows": self.total_rows,
            "valid_rows": self.valid_rows,
            "invalid_rows": self.invalid_rows,
            "imported_rows": self.imported_rows,
            "skipped_rows": self.skipped_rows,
            "dry_run": self.dry_run,
            "truncated": self.truncated,
            "ok": self.ok,
        }

    def to_dict(self, *, include_rows: bool = False) -> dict[str, Any]:
        result = self.summary()
        result["errors"] = [error.to_dict() for error in self.errors]
        if include_rows:
            result["rows"] = self.rows
        return result

    def write_error_csv(self, dest: Any, **kwargs: Any) -> int:
        """Write error rows (row_number, errors, raw columns) to CSV."""
        return export_error_rows(self, dest, **kwargs)


ImportResult = ValidationReport


def _decode_line(line: Any, encoding: str) -> str:
    if isinstance(line, bytes):
        return line.decode(encoding)
    return str(line)


def _open_source(
    source: Any, encoding: str, format: str = "csv"
) -> tuple[Iterator[Any], Callable[[], None]]:
    """Return (iterator, close) over lines/dicts without loading the source."""
    if isinstance(source, Path):
        handle = source.open("r", encoding=encoding, newline="")  # noqa: SIM115 - caller closes
        return iter(handle), handle.close
    if isinstance(source, bytes):
        return iter(io.StringIO(source.decode(encoding))), lambda: None
    if isinstance(source, str):
        stripped = source.lstrip("\ufeff \t\r\n")
        is_content = (
            "\n" in source
            or stripped.startswith(("[", "{"))
            or (format == "json" and not Path(source).exists())
        )
        if is_content and not Path(source).exists():
            return iter(io.StringIO(source.lstrip("\ufeff"))), lambda: None
        handle = Path(source).open("r", encoding=encoding, newline="")  # noqa: SIM115
        return iter(handle), handle.close
    if hasattr(source, "read") or hasattr(source, "__iter__"):
        return iter(source), lambda: None
    raise ImportFormatError(f"unsupported import source: {type(source).__name__}")


class Importer:
    """Configurable streaming importer; see module docstring for the API.

    ``mapping`` renames source columns to target fields (unmapped columns
    are kept unless ``drop_unmapped``). ``converters`` maps a target
    field to a callable applied to its value; ``computed_fields`` maps a
    new field to a callable receiving the mapped row. ``validator``
    receives the mapped row and may return ``None``/``True`` (valid), a
    replacement dict, ``False``, a message string or list of messages,
    or raise :class:`ValidationError` / ``ValueError``.

    Valid rows go to ``on_row(row)`` and/or ``on_chunk(list_of_rows)``
    (every ``chunk_size`` rows, plus a final partial chunk) and are
    collected into ``report.rows`` unless ``collect_rows=False`` — set
    that for large inputs. Callback exceptions propagate to the caller.
    """

    def __init__(
        self,
        format: str = "csv",
        *,
        mapping: Mapping[str, str] | None = None,
        drop_unmapped: bool = False,
        required_fields: Iterable[str] = (),
        converters: Mapping[str, Callable[[Any], Any]] | None = None,
        computed_fields: Mapping[str, Callable[[dict[str, Any]], Any]] | None = None,
        validator: Callable[[dict[str, Any]], Any] | None = None,
        dry_run: bool = False,
        collect_rows: bool = True,
        chunk_size: int | None = None,
        on_row: Callable[[dict[str, Any]], Any] | None = None,
        on_chunk: Callable[[list[dict[str, Any]]], Any] | None = None,
        max_errors: int | None = None,
        delimiter: str = ",",
        quotechar: str = '"',
        encoding: str = "utf-8-sig",
        strip_headers: bool = True,
        strip_values: bool = False,
        strict_columns: bool = True,
    ) -> None:
        self.format = normalize_format(format)
        self.mapping = dict(mapping or {})
        self.drop_unmapped = drop_unmapped
        self.required_fields = tuple(required_fields)
        self.converters = dict(converters or {})
        self.computed_fields = dict(computed_fields or {})
        self.validator = validator
        self.dry_run = dry_run
        self.collect_rows = collect_rows
        if chunk_size is not None and chunk_size < 1:
            raise ValueError("chunk_size must be >= 1")
        self.chunk_size = chunk_size
        self.on_row = on_row
        self.on_chunk = on_chunk
        self.max_errors = max_errors
        self.delimiter = delimiter
        self.quotechar = quotechar
        self.encoding = encoding
        self.strip_headers = strip_headers
        self.strip_values = strip_values
        self.strict_columns = strict_columns

    # -- raw row streams ------------------------------------------------------
    def _iter_csv(self, lines: Iterator[Any]) -> Iterator[tuple[int, Any, str | None]]:
        first = next(lines, None)
        if first is None:
            return
        if isinstance(first, Mapping):  # iterable of dicts, not CSV text
            yield 1, dict(first), None
            for number, item in enumerate(lines, start=2):
                if isinstance(item, Mapping):
                    yield number, dict(item), None
                else:
                    yield number, item, "row is not an object"
            return
        chained = chain([first], lines)
        text_lines = (_decode_line(line, self.encoding) for line in chained)
        reader = csv.DictReader(text_lines, delimiter=self.delimiter, quotechar=self.quotechar)
        if reader.fieldnames is None:
            return
        headers = []
        for name in reader.fieldnames:
            cleaned = name.lstrip("\ufeff")
            if self.strip_headers:
                cleaned = cleaned.strip()
            headers.append(cleaned)
        if len(set(headers)) != len(headers):
            raise ImportFormatError(f"duplicate CSV columns: {headers}")
        reader.fieldnames = headers
        for raw in reader:
            # reader.line_num is the physical line just read (header = 1).
            yield reader.line_num, raw, None

    def _iter_ndjson(self, lines: Iterator[Any]) -> Iterator[tuple[int, Any, str | None]]:
        for number, line in enumerate(lines, start=1):
            if isinstance(line, Mapping):
                yield number, dict(line), None
                continue
            text = _decode_line(line, self.encoding).strip().lstrip("\ufeff")
            if not text:
                yield number, None, "skip"
                continue
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError as exc:
                yield number, text, f"invalid JSON: {exc.msg}"
                continue
            if not isinstance(parsed, dict):
                yield number, parsed, "row is not a JSON object"
                continue
            yield number, parsed, None

    def _iter_json(self, lines: Iterator[Any]) -> Iterator[tuple[int, Any, str | None]]:
        first = next(lines, None)
        if isinstance(first, Mapping):
            yield 1, dict(first), None
            for number, item in enumerate(lines, start=2):
                if isinstance(item, Mapping):
                    yield number, dict(item), None
                else:
                    yield number, item, "row is not a JSON object"
            return
        text = (
            "".join(
                _decode_line(line, self.encoding)
                for line in ([first] if first is not None else []) + list(lines)
            )
            .lstrip("\ufeff")
            .strip()
        )
        if not text:
            return
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ImportFormatError(f"invalid JSON document: {exc}") from exc
        if isinstance(parsed, dict) and isinstance(parsed.get("rows"), list):
            parsed = parsed["rows"]
        elif isinstance(parsed, dict):
            parsed = [parsed]
        if not isinstance(parsed, list):
            raise ImportFormatError("JSON import expects an array of objects")
        for number, item in enumerate(parsed, start=1):
            if isinstance(item, dict):
                yield number, item, None
            else:
                yield number, item, "row is not a JSON object"

    def _iter_raw(self, source: Any) -> Iterator[tuple[int, Any, str | None]]:
        lines, close = _open_source(source, self.encoding, self.format)
        try:
            if self.format == "csv":
                yield from self._iter_csv(lines)
            elif self.format == "ndjson":
                yield from self._iter_ndjson(lines)
            else:
                yield from self._iter_json(lines)
        finally:
            close()

    # -- per-row pipeline -----------------------------------------------------
    def _process(self, raw: Any) -> tuple[dict[str, Any] | None, list[str]]:
        errors: list[str] = []
        if not isinstance(raw, Mapping):
            return None, ["row is not an object"]
        row: dict[str, Any] = {}
        for key, value in raw.items():
            if key is None:  # CSV row wider than the header
                if self.strict_columns:
                    errors.append(f"unexpected extra columns: {value!r}")
                continue
            if isinstance(value, str) and self.strip_values:
                value = value.strip()
            if key in self.mapping:
                row[self.mapping[key]] = value
            elif not self.drop_unmapped:
                row[key] = value
        for field_name, converter in self.converters.items():
            if field_name in row and row[field_name] is not None:
                try:
                    row[field_name] = converter(row[field_name])
                except Exception as exc:  # converter failure = row error
                    errors.append(f"{field_name}: {exc}")
        for field_name, compute in self.computed_fields.items():
            try:
                row[field_name] = compute(row)
            except Exception as exc:
                errors.append(f"{field_name}: {exc}")
        for field_name in self.required_fields:
            value = row.get(field_name)
            if value is None or (isinstance(value, str) and not value.strip()):
                errors.append(f"{field_name} is required")
        if self.validator is not None and not errors:
            try:
                result = self.validator(row)
            except ValidationError as exc:
                errors.extend(exc.messages)
            except ValueError as exc:
                errors.append(str(exc))
            else:
                if isinstance(result, Mapping):
                    row = dict(result)
                elif result is None or result is True:
                    pass
                elif isinstance(result, str):
                    errors.append(result)
                elif isinstance(result, Iterable):
                    errors.extend(str(m) for m in result)
                elif not result:
                    errors.append("validation failed")
        return (None if errors else row), errors

    def run(self, source: Any) -> ValidationReport:
        """Import ``source`` and return the :class:`ValidationReport`."""
        report = ValidationReport(format=self.format, dry_run=self.dry_run)
        chunk: list[dict[str, Any]] = []
        for row_number, raw, problem in self._iter_raw(source):
            if problem == "skip":
                report.skipped_rows += 1
                continue
            report.total_rows += 1
            if problem is not None:
                row, errors = None, [problem]
            else:
                row, errors = self._process(raw)
            if errors or row is None:
                report.invalid_rows += 1
                report.errors.append(RowError(row_number, errors, raw))
                if self.max_errors is not None and (report.invalid_rows >= self.max_errors):
                    report.truncated = True
                    break
                continue
            report.valid_rows += 1
            if self.collect_rows:
                report.rows.append(row)
            if not self.dry_run:
                report.imported_rows += 1
                if self.on_row is not None:
                    self.on_row(row)
                if self.on_chunk is not None:
                    chunk.append(row)
                    if self.chunk_size and len(chunk) >= self.chunk_size:
                        self.on_chunk(chunk)
                        chunk = []
        if chunk and not self.dry_run and self.on_chunk is not None:
            self.on_chunk(chunk)
        return report

    __call__ = run


def import_data(source: Any, format: str = "csv", **kwargs: Any) -> ValidationReport:
    return Importer(format, **kwargs).run(source)


def import_csv(source: Any, **kwargs: Any) -> ValidationReport:
    return Importer("csv", **kwargs).run(source)


def import_json(source: Any, **kwargs: Any) -> ValidationReport:
    return Importer("json", **kwargs).run(source)


def import_ndjson(source: Any, **kwargs: Any) -> ValidationReport:
    return Importer("ndjson", **kwargs).run(source)


def _json_default(value: Any) -> Any:
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (set, frozenset)):
        return sorted(value, key=repr)
    if isinstance(value, bytes):
        return base64.b64encode(value).decode("ascii")
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    raise TypeError(f"not JSON serializable: {type(value).__name__}")


def _as_record(row: Any) -> dict[str, Any]:
    if isinstance(row, Mapping):
        return dict(row)
    if is_dataclass(row) and not isinstance(row, type):
        return asdict(row)
    to_dict = getattr(row, "to_dict", None)
    if callable(to_dict):
        return dict(to_dict())
    if hasattr(row, "__dict__"):
        return dict(vars(row))
    raise ImportFormatError(f"cannot export row of type {type(row).__name__}")


class StreamingExporter:
    """Incremental CSV/JSON/NDJSON writer to a path or file-like object.

    ``columns`` selects/orders record fields (plain names, or
    ``(field, header)`` pairs); ``mapping`` renames record fields to
    output headers. Without either, CSV columns are inferred from the
    first row. ``bom=True`` prefixes a UTF-8 BOM (Excel-friendly CSV).
    """

    def __init__(
        self,
        dest: Any,
        format: str = "csv",
        *,
        columns: Iterable[str | tuple[str, str]] | None = None,
        mapping: Mapping[str, str] | None = None,
        delimiter: str = ",",
        quotechar: str = '"',
        quoting: int = csv.QUOTE_MINIMAL,
        encoding: str = "utf-8",
        bom: bool = False,
        indent: int | None = None,
        ensure_ascii: bool = False,
    ) -> None:
        self.format = normalize_format(format)
        self.mapping = dict(mapping or {})
        self.delimiter = delimiter
        self.quotechar = quotechar
        self.quoting = quoting
        self.encoding = encoding
        self.indent = indent
        self.ensure_ascii = ensure_ascii
        self.count = 0
        self._closed = False
        self._started = False
        self._fields: list[tuple[str, str]] | None = None
        if columns is not None:
            self._fields = [
                (c, self.mapping.get(c, c)) if isinstance(c, str) else (c[0], c[1]) for c in columns
            ]
        elif self.mapping:
            self._fields = list(self.mapping.items())
        self._owns_handle = False
        self._handle: Any = None
        self._binary = False
        if isinstance(dest, (str, Path)):
            self._handle = Path(dest).open("w", encoding=encoding, newline="")  # noqa: SIM115
            self._owns_handle = True
        elif hasattr(dest, "write"):
            self._handle = dest
            mode = getattr(dest, "mode", "")
            self._binary = "b" in mode or isinstance(dest, (io.RawIOBase, io.BufferedIOBase))
        else:
            raise ImportFormatError(f"unsupported export destination: {type(dest).__name__}")
        if bom:
            self._write("\ufeff")

    def _write(self, text: str) -> None:
        if self._binary:
            self._handle.write(text.encode(self.encoding))
        else:
            self._handle.write(text)

    def _project(self, record: dict[str, Any]) -> dict[str, Any]:
        if self._fields is None:
            return {self.mapping.get(k, k): v for k, v in record.items()}
        return {header: record.get(field_name) for field_name, header in self._fields}

    def _csv_cell(self, value: Any) -> Any:
        if value is None:
            return ""
        if isinstance(value, (bool, int, float, str)):
            return value
        if isinstance(value, (datetime, date, time)):
            return value.isoformat()
        return json.dumps(value, default=_json_default, ensure_ascii=self.ensure_ascii)

    def _write_csv_row(self, values: Iterable[Any]) -> None:
        buffer = io.StringIO()
        writer = csv.writer(
            buffer,
            delimiter=self.delimiter,
            quotechar=self.quotechar,
            quoting=self.quoting,  # type: ignore[arg-type]
            lineterminator="\n",
        )
        writer.writerow(list(values))
        self._write(buffer.getvalue())

    def write_row(self, row: Any) -> None:
        if self._closed:
            raise ImportExportError("exporter is closed")
        record = _as_record(row)
        if self._fields is None and self.format == "csv":
            self._fields = [(k, self.mapping.get(k, k)) for k in record]
        projected = self._project(record)
        if self.format == "csv":
            if not self._started:
                headers = [header for _, header in self._fields or []]
                self._write_csv_row(headers)
                self._started = True
            self._write_csv_row(self._csv_cell(v) for v in projected.values())
        elif self.format == "ndjson":
            self._write(
                json.dumps(
                    projected,
                    default=_json_default,
                    ensure_ascii=self.ensure_ascii,
                )
                + "\n"
            )
        else:  # json array, streamed
            prefix = "[\n" if not self._started else ",\n"
            self._started = True
            self._write(
                prefix
                + json.dumps(
                    projected,
                    default=_json_default,
                    ensure_ascii=self.ensure_ascii,
                    indent=self.indent,
                )
            )
        self.count += 1

    def write_rows(self, rows: Iterable[Any]) -> int:
        for row in rows:
            self.write_row(row)
        return self.count

    def close(self) -> int:
        if self._closed:
            return self.count
        self._closed = True
        if self.format == "json":
            self._write("\n]\n" if self._started else "[]\n")
        elif self.format == "csv" and not self._started and self._fields:
            self._write_csv_row([header for _, header in self._fields])
            self._started = True
        flush = getattr(self._handle, "flush", None)
        if callable(flush):
            flush()
        if self._owns_handle:
            self._handle.close()
        return self.count

    def __enter__(self) -> StreamingExporter:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


def export_data(rows: Iterable[Any], dest: Any, format: str = "csv", **kwargs: Any) -> int:
    """Export ``rows`` (any iterable) to ``dest``; returns the row count."""
    with StreamingExporter(dest, format, **kwargs) as exporter:
        return exporter.write_rows(rows)


def export_csv(rows: Iterable[Any], dest: Any, **kwargs: Any) -> int:
    return export_data(rows, dest, "csv", **kwargs)


def export_json(rows: Iterable[Any], dest: Any, **kwargs: Any) -> int:
    return export_data(rows, dest, "json", **kwargs)


def export_ndjson(rows: Iterable[Any], dest: Any, **kwargs: Any) -> int:
    return export_data(rows, dest, "ndjson", **kwargs)


def export_error_rows(
    report_or_errors: ValidationReport | Iterable[RowError],
    dest: Any,
    *,
    delimiter: str = ",",
    encoding: str = "utf-8",
) -> int:
    """Write import errors as CSV: row_number, errors, then raw columns."""
    errors = (
        report_or_errors.errors
        if isinstance(report_or_errors, ValidationReport)
        else list(report_or_errors)
    )
    raw_columns: list[str] = []
    for error in errors:
        if isinstance(error.row, Mapping):
            for key in error.row:
                name = "_extra" if key is None else str(key)
                if name not in raw_columns:
                    raw_columns.append(name)
        elif "_raw" not in raw_columns:
            raw_columns.append("_raw")
    records = []
    for error in errors:
        record: dict[str, Any] = {
            "row_number": error.row_number,
            "errors": error.message,
        }
        if isinstance(error.row, Mapping):
            for key, value in error.row.items():
                record["_extra" if key is None else str(key)] = value
        else:
            record["_raw"] = error.row
        records.append(record)
    return export_csv(
        records,
        dest,
        columns=["row_number", "errors", *raw_columns],
        delimiter=delimiter,
        encoding=encoding,
    )
