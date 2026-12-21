"""Repository protocol over dict records, with in-memory and SQLite impls."""

from __future__ import annotations

import datetime
import json
import re
import sqlite3
import threading
from collections.abc import Iterable, Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol, Self

Record = dict[str, Any]

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class Repository(Protocol):
    """Minimal CRUD contract the admin needs. Records are plain dicts."""

    def list(self) -> list[Record]: ...

    def get(self, record_id: Any) -> Record | None: ...

    def create(self, data: Mapping[str, Any]) -> Record: ...

    def update(self, record_id: Any, data: Mapping[str, Any]) -> Record | None: ...

    def delete(self, record_id: Any) -> bool: ...


def _ids_match(stored: Any, wanted: Any) -> bool:
    return stored == wanted or str(stored) == str(wanted)


class InMemoryRepository:
    """Dict-backed repository; auto-assigns integer ids when missing."""

    def __init__(
        self,
        records: Iterable[Mapping[str, Any]] = (),
        *,
        id_field: str = "id",
    ) -> None:
        self.id_field = id_field
        self._records: list[Record] = []
        self._lock = threading.Lock()
        for record in records:
            self.create(record)

    def _next_id(self) -> int:
        numeric = [
            int(r[self.id_field]) for r in self._records if isinstance(r.get(self.id_field), int)
        ]
        return max(numeric, default=0) + 1

    def list(self) -> list[Record]:
        return [dict(record) for record in self._records]

    def get(self, record_id: Any) -> Record | None:
        for record in self._records:
            if _ids_match(record.get(self.id_field), record_id):
                return dict(record)
        return None

    def create(self, data: Mapping[str, Any]) -> Record:
        with self._lock:
            record = dict(data)
            if record.get(self.id_field) is None:
                record[self.id_field] = self._next_id()
            elif self.get(record[self.id_field]) is not None:
                raise ValueError(f"duplicate {self.id_field}: {record[self.id_field]!r}")
            self._records.append(record)
            return dict(record)

    def update(self, record_id: Any, data: Mapping[str, Any]) -> Record | None:
        with self._lock:
            for record in self._records:
                if _ids_match(record.get(self.id_field), record_id):
                    for key, value in data.items():
                        if key != self.id_field:
                            record[key] = value
                    return dict(record)
            return None

    def delete(self, record_id: Any) -> bool:
        with self._lock:
            before = len(self._records)
            self._records = [
                r for r in self._records if not _ids_match(r.get(self.id_field), record_id)
            ]
            return len(self._records) != before

    def count(self) -> int:
        return len(self._records)


def _quote(identifier: str) -> str:
    if not _IDENT_RE.match(identifier):
        raise ValueError(f"invalid SQL identifier: {identifier!r}")
    return f'"{identifier}"'


def _encode(value: Any) -> Any:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (datetime.datetime, datetime.date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return value


class SQLiteRepository:
    """SQLite table-backed repository.

    Columns are created without a declared type (no affinity), so integers
    and reals round-trip as numbers; booleans are stored as 0/1, dates as
    ISO strings and dict/list values as JSON text. Unknown keys on
    create/update add a column automatically.
    """

    def __init__(
        self,
        path: str | Path = ":memory:",
        *,
        table: str = "records",
        columns: Iterable[str] = (),
        id_field: str = "id",
    ) -> None:
        self.table = table
        self.id_field = id_field
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        id_def = (
            f"{_quote(id_field)} INTEGER PRIMARY KEY AUTOINCREMENT"
            if id_field == "id"
            else f"{_quote(id_field)} PRIMARY KEY"
        )
        extra = [c for c in columns if c != id_field]
        column_defs = ", ".join([id_def, *(_quote(c) for c in extra)])
        with self._lock:
            self._conn.execute(f"CREATE TABLE IF NOT EXISTS {_quote(table)} ({column_defs})")
            self._conn.commit()
            self._columns = self._read_columns()

    def _read_columns(self) -> list[str]:
        rows = self._conn.execute(f"PRAGMA table_info({_quote(self.table)})").fetchall()
        return [str(row["name"]) for row in rows]

    def _ensure_columns(self, keys: Iterable[str]) -> None:
        for key in keys:
            if key not in self._columns:
                self._conn.execute(f"ALTER TABLE {_quote(self.table)} ADD COLUMN {_quote(key)}")
                self._columns.append(key)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _coerce_id(self, record_id: Any) -> Any:
        if self.id_field == "id" and isinstance(record_id, str):
            try:
                return int(record_id)
            except ValueError:
                return record_id
        return record_id

    def list(self) -> list[Record]:
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM {_quote(self.table)} ORDER BY {_quote(self.id_field)}"
            ).fetchall()
        return [dict(row) for row in rows]

    def get(self, record_id: Any) -> Record | None:
        with self._lock:
            row = self._conn.execute(
                f"SELECT * FROM {_quote(self.table)} WHERE {_quote(self.id_field)} = ?",
                (self._coerce_id(record_id),),
            ).fetchone()
        return dict(row) if row else None

    def create(self, data: Mapping[str, Any]) -> Record:
        values = {k: _encode(v) for k, v in data.items() if v is not None}
        with self._lock:
            self._ensure_columns(values.keys())
            if values:
                names = ", ".join(_quote(k) for k in values)
                marks = ", ".join("?" for _ in values)
                cursor = self._conn.execute(
                    f"INSERT INTO {_quote(self.table)} ({names}) VALUES ({marks})",
                    list(values.values()),
                )
            else:
                cursor = self._conn.execute(f"INSERT INTO {_quote(self.table)} DEFAULT VALUES")
            self._conn.commit()
            new_id = values.get(self.id_field, cursor.lastrowid)
        created = self.get(new_id)
        assert created is not None
        return created

    def update(self, record_id: Any, data: Mapping[str, Any]) -> Record | None:
        values = {k: _encode(v) for k, v in data.items() if k != self.id_field}
        if self.get(record_id) is None:
            return None
        if values:
            with self._lock:
                self._ensure_columns(values.keys())
                assignments = ", ".join(f"{_quote(k)} = ?" for k in values)
                self._conn.execute(
                    f"UPDATE {_quote(self.table)} SET {assignments} "
                    f"WHERE {_quote(self.id_field)} = ?",
                    [*values.values(), self._coerce_id(record_id)],
                )
                self._conn.commit()
        return self.get(record_id)

    def delete(self, record_id: Any) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                f"DELETE FROM {_quote(self.table)} WHERE {_quote(self.id_field)} = ?",
                (self._coerce_id(record_id),),
            )
            self._conn.commit()
            return cursor.rowcount > 0

    def count(self) -> int:
        with self._lock:
            row = self._conn.execute(f"SELECT COUNT(*) AS n FROM {_quote(self.table)}").fetchone()
        return int(row["n"]) if row else 0
