"""Submission storage (in-memory + SQLite) with CSV/JSON export."""

from __future__ import annotations

import builtins
import csv
import datetime
import io
import json
import sqlite3
import threading
from dataclasses import dataclass
from dataclasses import field as dc_field
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol, Self

from spanstack_forms.fields import FileValue


def json_safe(value: Any) -> Any:
    """Convert cleaned form values to JSON-safe data.

    File values become metadata only (no bytes); dates/datetimes ISO
    strings; Decimals strings; bytes become ``{"size": n}``.
    """
    if isinstance(value, FileValue):
        return value.to_dict()
    if isinstance(value, (datetime.datetime, datetime.date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (bytes, bytearray)):
        return {"size": len(value)}
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


@dataclass
class Submission:
    id: int
    form_name: str
    data: dict[str, Any]
    created_at: str
    metadata: dict[str, Any] = dc_field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "form_name": self.form_name,
            "data": json_safe(self.data),
            "created_at": self.created_at,
            "metadata": json_safe(self.metadata),
        }


def _now_iso() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat()


def _csv_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        text = json.dumps(json_safe(value), ensure_ascii=False)
    elif isinstance(value, bool):
        text = "true" if value else "false"
    else:
        text = str(json_safe(value))
    # Spreadsheet formula-injection guard.
    if text[:1] in ("=", "+", "-", "@", "\t", "\r"):
        text = "'" + text
    return text


def export_csv(submissions: list[Submission], *, fields: list[str] | None = None) -> str:
    columns = list(fields) if fields else []
    if not columns:
        for submission in submissions:
            for key in submission.data:
                if key not in columns:
                    columns.append(key)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["id", "form_name", "created_at", *columns])
    for submission in submissions:
        writer.writerow(
            [
                submission.id,
                submission.form_name,
                submission.created_at,
                *[_csv_cell(submission.data.get(column)) for column in columns],
            ]
        )
    return buffer.getvalue()


def export_json(submissions: list[Submission]) -> str:
    return json.dumps(
        [submission.to_dict() for submission in submissions],
        ensure_ascii=False,
        indent=2,
    )


class SubmissionStore(Protocol):
    def save(
        self,
        form_name: str,
        data: dict[str, Any],
        *,
        metadata: dict[str, Any] | None = None,
    ) -> Submission: ...

    def get(self, submission_id: int) -> Submission | None: ...

    def list(
        self,
        form_name: str | None = None,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[Submission]: ...

    def count(self, form_name: str | None = None) -> int: ...

    def delete(self, submission_id: int) -> bool: ...


class _ExportMixin:
    def list(  # pragma: no cover - provided by subclasses
        self,
        form_name: str | None = None,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[Submission]:
        raise NotImplementedError

    def export_csv(
        self, form_name: str | None = None, *, fields: builtins.list[str] | None = None
    ) -> str:
        return export_csv(self.list(form_name), fields=fields)

    def export_json(self, form_name: str | None = None) -> str:
        return export_json(self.list(form_name))


class InMemorySubmissionStore(_ExportMixin):
    def __init__(self) -> None:
        self._items: dict[int, Submission] = {}
        self._next_id = 1
        self._lock = threading.Lock()

    def save(
        self,
        form_name: str,
        data: dict[str, Any],
        *,
        metadata: dict[str, Any] | None = None,
    ) -> Submission:
        with self._lock:
            submission = Submission(
                id=self._next_id,
                form_name=form_name,
                data=dict(data),
                created_at=_now_iso(),
                metadata=dict(metadata or {}),
            )
            self._items[submission.id] = submission
            self._next_id += 1
            return submission

    def get(self, submission_id: int) -> Submission | None:
        return self._items.get(submission_id)

    def list(
        self,
        form_name: str | None = None,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[Submission]:
        items = [
            item
            for item in sorted(self._items.values(), key=lambda s: s.id)
            if form_name is None or item.form_name == form_name
        ]
        items = items[offset:]
        return items[:limit] if limit is not None else items

    def count(self, form_name: str | None = None) -> int:
        return len(self.list(form_name))

    def delete(self, submission_id: int) -> bool:
        return self._items.pop(submission_id, None) is not None


class SQLiteSubmissionStore(_ExportMixin):
    """SQLite-backed store; ``path`` may be ``":memory:"``."""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS spanstack_form_submissions ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "form_name TEXT NOT NULL, data_json TEXT NOT NULL, "
                "metadata_json TEXT NOT NULL, created_at TEXT NOT NULL)"
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @staticmethod
    def _row_to_submission(row: sqlite3.Row) -> Submission:
        return Submission(
            id=int(row["id"]),
            form_name=str(row["form_name"]),
            data=json.loads(row["data_json"]),
            created_at=str(row["created_at"]),
            metadata=json.loads(row["metadata_json"]),
        )

    def save(
        self,
        form_name: str,
        data: dict[str, Any],
        *,
        metadata: dict[str, Any] | None = None,
    ) -> Submission:
        created_at = _now_iso()
        safe_data = json_safe(data)
        safe_metadata = json_safe(metadata or {})
        with self._lock:
            cursor = self._conn.execute(
                "INSERT INTO spanstack_form_submissions "
                "(form_name, data_json, metadata_json, created_at) VALUES (?, ?, ?, ?)",
                (
                    form_name,
                    json.dumps(safe_data, ensure_ascii=False),
                    json.dumps(safe_metadata, ensure_ascii=False),
                    created_at,
                ),
            )
            self._conn.commit()
            submission_id = int(cursor.lastrowid or 0)
        return Submission(
            id=submission_id,
            form_name=form_name,
            data=safe_data,
            created_at=created_at,
            metadata=safe_metadata,
        )

    def get(self, submission_id: int) -> Submission | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM spanstack_form_submissions WHERE id = ?",
                (submission_id,),
            ).fetchone()
        return self._row_to_submission(row) if row else None

    def list(
        self,
        form_name: str | None = None,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[Submission]:
        query = "SELECT * FROM spanstack_form_submissions"
        params: list[Any] = []
        if form_name is not None:
            query += " WHERE form_name = ?"
            params.append(form_name)
        query += " ORDER BY id ASC LIMIT ? OFFSET ?"
        params.extend([-1 if limit is None else limit, offset])
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [self._row_to_submission(row) for row in rows]

    def count(self, form_name: str | None = None) -> int:
        with self._lock:
            if form_name is None:
                row = self._conn.execute(
                    "SELECT COUNT(*) AS n FROM spanstack_form_submissions"
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT COUNT(*) AS n FROM spanstack_form_submissions WHERE form_name = ?",
                    (form_name,),
                ).fetchone()
        return int(row["n"]) if row else 0

    def delete(self, submission_id: int) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                "DELETE FROM spanstack_form_submissions WHERE id = ?",
                (submission_id,),
            )
            self._conn.commit()
            return cursor.rowcount > 0
