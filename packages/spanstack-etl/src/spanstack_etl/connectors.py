"""ETL connectors: CSV / JSON / NDJSON / SQLite / iterable sources and sinks.

Sources yield row dicts one at a time where the format allows it (CSV,
NDJSON, SQLite cursor, iterables); JSON is whole-document because the
stdlib has no streaming JSON parser.  Sinks accept rows one at a time
(``open`` / ``write_row`` / ``close``); the JSON sink necessarily
buffers until ``close``.  Dates, datetimes, ``Decimal``, ``UUID`` and
``Path`` values are written as ISO/text forms.
"""

from __future__ import annotations

import csv
import json
import sqlite3
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import IO, Any, Protocol, Self, runtime_checkable
from uuid import UUID


class ETLError(Exception):
    """Base error for spanstack-etl."""


class ConnectorError(ETLError):
    """A source or sink could not read/write as configured."""


@runtime_checkable
class Source(Protocol):
    """Anything that yields row dicts."""

    def read(self) -> Iterator[dict[str, Any]]: ...


@runtime_checkable
class Sink(Protocol):
    """Anything that accepts row dicts one at a time."""

    def open(self) -> None: ...

    def write_row(self, row: Mapping[str, Any]) -> None: ...

    def close(self) -> None: ...

    def abort(self) -> None:
        """Discard/roll back partial output after a failed run."""
        ...


def json_default(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (UUID, Path)):
        return str(value)
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    if isinstance(value, (set, frozenset)):
        return sorted(value, key=repr)
    raise TypeError(f"not JSON serializable: {type(value).__name__}")


def _cell(value: Any) -> Any:
    """CSV/SQLite cell form: scalars pass, dates ISO, nested as JSON text."""
    if isinstance(value, bool):
        return int(value)
    if value is None or isinstance(value, (str, int, float)):
        return value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (UUID, Path)):
        return str(value)
    return json.dumps(value, default=json_default)


def _check_row(row: Any, where: str) -> dict[str, Any]:
    if not isinstance(row, Mapping):
        raise ConnectorError(f"{where}: expected a row object, got {type(row).__name__}")
    return dict(row)


# ---------------------------------------------------------------- sources


class IterableSource:
    """Rows from any iterable of dicts (generators included; one pass)."""

    def __init__(self, rows: Iterable[Mapping[str, Any]]) -> None:
        self._rows = rows

    def read(self) -> Iterator[dict[str, Any]]:
        for row in self._rows:
            yield _check_row(row, "IterableSource")


class CsvSource:
    """Streaming CSV reader. ``source`` is a path or a text file-like."""

    def __init__(
        self,
        source: str | Path | IO[str],
        *,
        delimiter: str = ",",
        encoding: str = "utf-8-sig",
    ) -> None:
        self.source = source
        self.delimiter = delimiter
        self.encoding = encoding

    def read(self) -> Iterator[dict[str, Any]]:
        if isinstance(self.source, (str, Path)):
            handle: IO[str] = open(self.source, newline="", encoding=self.encoding)  # noqa: SIM115 - closed in finally
            close = True
        else:
            handle, close = self.source, False
        try:
            reader = csv.DictReader(handle, delimiter=self.delimiter)
            if reader.fieldnames is None:
                return
            if len(set(reader.fieldnames)) != len(reader.fieldnames):
                raise ConnectorError(f"CsvSource: duplicate headers {reader.fieldnames!r}")
            for raw in reader:
                if None in raw:  # more cells than headers
                    raise ConnectorError(
                        f"CsvSource: line {reader.line_num} has extra cells {raw[None]!r}"
                    )
                yield {k: (v if v is not None else "") for k, v in raw.items()}
        finally:
            if close:
                handle.close()


class JsonSource:
    """Whole-document JSON: an array of objects, one object, or {"rows": [...]}."""

    def __init__(
        self, source: str | Path | IO[str] | bytes, *, encoding: str = "utf-8-sig"
    ) -> None:
        self.source = source
        self.encoding = encoding

    def read(self) -> Iterator[dict[str, Any]]:
        if isinstance(self.source, (str, Path)):
            text = Path(self.source).read_text(encoding=self.encoding)
        elif isinstance(self.source, bytes):
            text = self.source.decode(self.encoding)
        else:
            text = self.source.read()
            if isinstance(text, bytes):
                text = text.decode(self.encoding)
        try:
            document = json.loads(text.lstrip("\ufeff"))
        except json.JSONDecodeError as exc:
            raise ConnectorError(f"JsonSource: invalid JSON: {exc}") from exc
        if isinstance(document, Mapping) and "rows" in document:
            document = document["rows"]
        if isinstance(document, Mapping):
            document = [document]
        if not isinstance(document, list):
            raise ConnectorError("JsonSource: expected an array of objects")
        for row in document:
            yield _check_row(row, "JsonSource")


class NdjsonSource:
    """Streaming newline-delimited JSON reader; blank lines are skipped."""

    def __init__(self, source: str | Path | IO[str], *, encoding: str = "utf-8-sig") -> None:
        self.source = source
        self.encoding = encoding

    def read(self) -> Iterator[dict[str, Any]]:
        if isinstance(self.source, (str, Path)):
            handle: IO[str] = open(self.source, encoding=self.encoding)  # noqa: SIM115 - closed in finally
            close = True
        else:
            handle, close = self.source, False
        try:
            for number, line in enumerate(handle, start=1):
                line = line.strip().lstrip("\ufeff")
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ConnectorError(f"NdjsonSource: line {number}: {exc}") from exc
                yield _check_row(row, f"NdjsonSource line {number}")
        finally:
            if close:
                handle.close()


class SqliteSource:
    """Rows from a SQLite table or query, streamed via the cursor."""

    def __init__(
        self,
        database: str | Path,
        *,
        table: str | None = None,
        query: str | None = None,
        params: Iterable[Any] = (),
    ) -> None:
        if (table is None) == (query is None):
            raise ConnectorError("SqliteSource needs exactly one of table= or query=")
        self.database = str(database)
        self.table = table
        self.query = query
        self.params = tuple(params)

    def read(self) -> Iterator[dict[str, Any]]:
        sql = self.query or f'SELECT * FROM "{_ident(self.table or "")}"'
        conn = sqlite3.connect(self.database)
        try:
            cursor = conn.execute(sql, self.params)
            columns = [d[0] for d in cursor.description or []]
            for values in cursor:
                yield dict(zip(columns, values, strict=True))
        except sqlite3.Error as exc:
            raise ConnectorError(f"SqliteSource: {exc}") from exc
        finally:
            conn.close()


def _ident(name: str) -> str:
    if not name or '"' in name or "\x00" in name:
        raise ConnectorError(f"invalid SQLite identifier: {name!r}")
    return name


# ------------------------------------------------------------------ sinks


class _BaseSink:
    """Shared write()/context-manager behaviour for sinks."""

    def open(self) -> None:  # noqa: B027 - optional hook, not abstract
        pass

    def write_row(self, row: Mapping[str, Any]) -> None:
        raise NotImplementedError

    def close(self) -> None:  # noqa: B027 - optional hook, not abstract
        pass

    def abort(self) -> None:
        self.close()

    def write(self, rows: Iterable[Mapping[str, Any]]) -> int:
        """Write every row; returns the count. Aborts on error."""
        count = 0
        self.open()
        try:
            for row in rows:
                self.write_row(row)
                count += 1
        except BaseException:
            self.abort()
            raise
        self.close()
        return count

    def __enter__(self) -> Self:
        self.open()
        return self

    def __exit__(self, exc_type: object, *exc: object) -> None:
        if exc_type is None:
            self.close()
        else:
            self.abort()


class ListSink(_BaseSink):
    """Collect rows in memory (``.rows``); handy for tests and small loads."""

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def open(self) -> None:
        self.rows = []

    def write_row(self, row: Mapping[str, Any]) -> None:
        self.rows.append(dict(row))


MemorySink = ListSink


class CsvSink(_BaseSink):
    """Streaming CSV writer.

    ``fieldnames`` fixes the columns; when omitted they are taken from
    the first row, and a later row with extra keys is an error (missing
    keys write empty cells).  ``mode="a"`` appends without a header
    unless the file is empty.
    """

    def __init__(
        self,
        dest: str | Path | IO[str],
        *,
        fieldnames: Iterable[str] | None = None,
        delimiter: str = ",",
        encoding: str = "utf-8",
        mode: str = "w",
    ) -> None:
        if mode not in ("w", "a"):
            raise ConnectorError(f"CsvSink mode must be 'w' or 'a', got {mode!r}")
        self.dest = dest
        self.fieldnames = list(fieldnames) if fieldnames is not None else None
        self.delimiter = delimiter
        self.encoding = encoding
        self.mode = mode
        self._handle: IO[str] | None = None
        self._writer: csv.DictWriter | None = None
        self._own_handle = False

    def open(self) -> None:
        self._writer = None
        if isinstance(self.dest, (str, Path)):
            path = Path(self.dest)
            needs_header = self.mode == "w" or not path.exists() or path.stat().st_size == 0
            self._handle = open(path, self.mode, newline="", encoding=self.encoding)  # noqa: SIM115 - sink owns it
            self._own_handle = True
        else:
            needs_header = self.mode == "w"
            self._handle = self.dest
            self._own_handle = False
        self._needs_header = needs_header
        if self.fieldnames is not None:
            self._start_writer(self.fieldnames)

    def _start_writer(self, fieldnames: list[str]) -> None:
        assert self._handle is not None
        self._writer = csv.DictWriter(
            self._handle,
            fieldnames=fieldnames,
            delimiter=self.delimiter,
            extrasaction="raise",
        )
        if self._needs_header:
            self._writer.writeheader()

    def write_row(self, row: Mapping[str, Any]) -> None:
        if self._handle is None:
            raise ConnectorError("CsvSink.write_row before open()")
        if self._writer is None:
            self.fieldnames = list(row)
            self._start_writer(self.fieldnames)
        assert self._writer is not None
        try:
            self._writer.writerow({k: _cell(v) for k, v in row.items()})
        except ValueError as exc:
            raise ConnectorError(f"CsvSink: {exc} (fix fieldnames= up front)") from exc

    def close(self) -> None:
        if self._writer is None and self._handle is not None and self.fieldnames:
            self._start_writer(self.fieldnames)  # header-only file for zero rows
        if self._handle is not None:
            self._handle.flush()
            if self._own_handle:
                self._handle.close()
        self._handle = None
        self._writer = None


class NdjsonSink(_BaseSink):
    """Streaming NDJSON writer (one JSON object per line)."""

    def __init__(
        self, dest: str | Path | IO[str], *, encoding: str = "utf-8", mode: str = "w"
    ) -> None:
        if mode not in ("w", "a"):
            raise ConnectorError(f"NdjsonSink mode must be 'w' or 'a', got {mode!r}")
        self.dest = dest
        self.encoding = encoding
        self.mode = mode
        self._handle: IO[str] | None = None
        self._own_handle = False

    def open(self) -> None:
        if isinstance(self.dest, (str, Path)):
            self._handle = open(self.dest, self.mode, encoding=self.encoding)  # noqa: SIM115 - sink owns it
            self._own_handle = True
        else:
            self._handle, self._own_handle = self.dest, False

    def write_row(self, row: Mapping[str, Any]) -> None:
        if self._handle is None:
            raise ConnectorError("NdjsonSink.write_row before open()")
        self._handle.write(json.dumps(dict(row), default=json_default) + "\n")

    def close(self) -> None:
        if self._handle is not None:
            self._handle.flush()
            if self._own_handle:
                self._handle.close()
        self._handle = None


class JsonSink(_BaseSink):
    """JSON array writer. Buffers all rows; writes the document on close."""

    def __init__(
        self, dest: str | Path | IO[str], *, encoding: str = "utf-8", indent: int | None = 2
    ) -> None:
        self.dest = dest
        self.encoding = encoding
        self.indent = indent
        self._rows: list[dict[str, Any]] = []

    def open(self) -> None:
        self._rows = []

    def write_row(self, row: Mapping[str, Any]) -> None:
        self._rows.append(dict(row))

    def abort(self) -> None:
        self._rows = []

    def close(self) -> None:
        text = json.dumps(self._rows, default=json_default, indent=self.indent)
        if isinstance(self.dest, (str, Path)):
            Path(self.dest).write_text(text + "\n", encoding=self.encoding)
        else:
            self.dest.write(text + "\n")
        self._rows = []


_SQL_TYPES = ((bool, "INTEGER"), (int, "INTEGER"), (float, "REAL"))


def _sql_type(value: Any) -> str:
    for kind, name in _SQL_TYPES:
        if isinstance(value, kind):
            return name
    return "TEXT"


class SqliteSink(_BaseSink):
    """Insert rows into a SQLite table, creating it when needed.

    ``mode="replace"`` drops and recreates the table on open (once the
    first row fixes the columns); ``"append"`` inserts into the
    existing table, creating it if absent.  Column types are inferred
    from the first row unless ``columns={name: sql_type}`` is given.
    The whole load is one transaction: ``abort`` rolls it back.
    """

    def __init__(
        self,
        database: str | Path,
        table: str,
        *,
        mode: str = "append",
        columns: Mapping[str, str] | None = None,
    ) -> None:
        if mode not in ("append", "replace"):
            raise ConnectorError(f"SqliteSink mode must be append/replace, got {mode!r}")
        self.database = str(database)
        self.table = _ident(table)
        self.mode = mode
        self.columns = dict(columns) if columns else None
        self._conn: sqlite3.Connection | None = None
        self._ready = False

    def open(self) -> None:
        # Explicit transaction (autocommit mode) so abort() rolls back
        # DDL (DROP/CREATE for replace) as well as the inserts.
        self._conn = sqlite3.connect(self.database, isolation_level=None)
        self._conn.execute("BEGIN")
        self._ready = False
        if self.columns:
            self._create(self.columns)

    def _create(self, columns: Mapping[str, str]) -> None:
        assert self._conn is not None
        if self.mode == "replace":
            self._conn.execute(f'DROP TABLE IF EXISTS "{self.table}"')
        defs = ", ".join(f'"{_ident(name)}" {kind}' for name, kind in columns.items())
        self._conn.execute(f'CREATE TABLE IF NOT EXISTS "{self.table}" ({defs})')
        self.columns = dict(columns)
        self._ready = True

    def write_row(self, row: Mapping[str, Any]) -> None:
        if self._conn is None:
            raise ConnectorError("SqliteSink.write_row before open()")
        if not self._ready:
            self._create({name: _sql_type(value) for name, value in row.items()})
        assert self.columns is not None
        names = list(self.columns)
        marks = ", ".join("?" for _ in names)
        cols = ", ".join(f'"{name}"' for name in names)
        try:
            self._conn.execute(
                f'INSERT INTO "{self.table}" ({cols}) VALUES ({marks})',
                tuple(_cell(row.get(name)) for name in names),
            )
        except sqlite3.Error as exc:
            raise ConnectorError(f"SqliteSink: {exc}") from exc

    def close(self) -> None:
        if self._conn is not None:
            if not self._ready and self.mode == "replace":
                # Zero rows: still honour replace by clearing the table.
                self._conn.execute(f'DROP TABLE IF EXISTS "{self.table}"')
            self._conn.execute("COMMIT")
            self._conn.close()
        self._conn = None
        self._ready = False

    def abort(self) -> None:
        if self._conn is not None:
            self._conn.execute("ROLLBACK")
            self._conn.close()
        self._conn = None
        self._ready = False


_SOURCE_BY_FORMAT = {"csv": CsvSource, "json": JsonSource, "ndjson": NdjsonSource}
_SINK_BY_FORMAT = {"csv": CsvSink, "json": JsonSink, "ndjson": NdjsonSink}
_FORMAT_BY_SUFFIX = {
    ".csv": "csv",
    ".json": "json",
    ".ndjson": "ndjson",
    ".jsonl": "ndjson",
}


def infer_format(path: str | Path) -> str:
    suffix = Path(path).suffix.lower()
    try:
        return _FORMAT_BY_SUFFIX[suffix]
    except KeyError:
        raise ConnectorError(
            f"cannot infer format from {path!r}; pass format=csv/json/ndjson "
            "or use SqliteSource/SqliteSink"
        ) from None


def source_for(path: str | Path, format: str | None = None, **kwargs: Any) -> Source:
    """Build a file source, inferring the format from the suffix."""
    fmt = (format or infer_format(path)).lower()
    try:
        return _SOURCE_BY_FORMAT[fmt](path, **kwargs)
    except KeyError:
        raise ConnectorError(f"unknown source format {fmt!r}") from None


def sink_for(path: str | Path, format: str | None = None, **kwargs: Any) -> _BaseSink:
    """Build a file sink, inferring the format from the suffix."""
    fmt = (format or infer_format(path)).lower()
    try:
        return _SINK_BY_FORMAT[fmt](path, **kwargs)
    except KeyError:
        raise ConnectorError(f"unknown sink format {fmt!r}") from None
