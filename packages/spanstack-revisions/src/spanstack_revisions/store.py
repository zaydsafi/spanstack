"""Revision stores: in-memory and SQLite, behind one protocol.

Stores own version numbering: ``append`` assigns the next version for
the entity from a high-water mark, so numbers are never reused even
after pruning.  Every read returns deep copies.
"""

from __future__ import annotations

import copy
import json
import sqlite3
import threading
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol, Self, runtime_checkable

from .models import Revision, RevisionError, ensure_utc


@runtime_checkable
class RevisionStore(Protocol):
    """Persistence interface used by :class:`~.core.Revisions`."""

    def append(
        self,
        *,
        entity_type: str,
        entity_id: str,
        data: dict[str, Any],
        author: str | None,
        message: str | None,
        timestamp: datetime,
        restored_from: int | None,
    ) -> Revision:
        """Store a snapshot under the entity's next version number."""
        ...

    def get(self, entity_type: str, entity_id: str, version: int) -> Revision | None: ...

    def latest(self, entity_type: str, entity_id: str) -> Revision | None: ...

    def list_revisions(
        self, entity_type: str, entity_id: str, *, descending: bool = True
    ) -> list[Revision]: ...

    def count(self, entity_type: str, entity_id: str) -> int: ...

    def entities(self, entity_type: str | None = None) -> list[tuple[str, str]]: ...

    def delete(self, entity_type: str, entity_id: str, versions: Iterable[int]) -> int: ...


def _clone(revision: Revision) -> Revision:
    return Revision(
        entity_type=revision.entity_type,
        entity_id=revision.entity_id,
        version=revision.version,
        data=copy.deepcopy(revision.data),
        author=revision.author,
        message=revision.message,
        timestamp=revision.timestamp,
        restored_from=revision.restored_from,
    )


class InMemoryRevisionStore:
    """Process-local store; the default. Accepts any deep-copyable data."""

    def __init__(self) -> None:
        self._rows: dict[tuple[str, str], dict[int, Revision]] = {}
        self._high_water: dict[tuple[str, str], int] = {}
        self._lock = threading.Lock()

    def append(self, *, entity_type, entity_id, data, author, message, timestamp, restored_from):
        key = (entity_type, entity_id)
        with self._lock:
            version = self._high_water.get(key, 0) + 1
            revision = Revision(
                entity_type=entity_type,
                entity_id=entity_id,
                version=version,
                data=copy.deepcopy(data),
                author=author,
                message=message,
                timestamp=ensure_utc(timestamp),
                restored_from=restored_from,
            )
            self._rows.setdefault(key, {})[version] = revision
            self._high_water[key] = version
            return _clone(revision)

    def get(self, entity_type: str, entity_id: str, version: int) -> Revision | None:
        with self._lock:
            revision = self._rows.get((entity_type, entity_id), {}).get(version)
            return _clone(revision) if revision is not None else None

    def latest(self, entity_type: str, entity_id: str) -> Revision | None:
        with self._lock:
            rows = self._rows.get((entity_type, entity_id), {})
            return _clone(rows[max(rows)]) if rows else None

    def list_revisions(self, entity_type: str, entity_id: str, *, descending: bool = True):
        with self._lock:
            rows = [
                self._rows.get((entity_type, entity_id), {})[v]
                for v in sorted(self._rows.get((entity_type, entity_id), {}), reverse=descending)
            ]
            return [_clone(r) for r in rows]

    def count(self, entity_type: str, entity_id: str) -> int:
        with self._lock:
            return len(self._rows.get((entity_type, entity_id), {}))

    def entities(self, entity_type: str | None = None) -> list[tuple[str, str]]:
        with self._lock:
            return sorted(
                key
                for key, rows in self._rows.items()
                if rows and (entity_type is None or key[0] == entity_type)
            )

    def delete(self, entity_type: str, entity_id: str, versions: Iterable[int]) -> int:
        with self._lock:
            rows = self._rows.get((entity_type, entity_id), {})
            removed = sum(1 for v in versions if rows.pop(v, None) is not None)
            return removed

    def clear(self) -> None:
        with self._lock:
            self._rows.clear()
            self._high_water.clear()


_SCHEMA = """
CREATE TABLE IF NOT EXISTS spanstack_revisions (
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    data TEXT NOT NULL,
    author TEXT,
    message TEXT,
    timestamp TEXT NOT NULL,
    restored_from INTEGER,
    PRIMARY KEY (entity_type, entity_id, version)
);
CREATE TABLE IF NOT EXISTS spanstack_revision_counters (
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    high_water INTEGER NOT NULL,
    PRIMARY KEY (entity_type, entity_id)
);
"""


class SQLiteRevisionStore:
    """SQLite-backed store. Snapshot data must be JSON-serializable.

    ``path`` may be a filesystem path or ``":memory:"``.  A lock plus
    ``BEGIN IMMEDIATE`` makes version assignment safe across threads of
    this process; concurrent writers in *other* processes can still
    contend on the database lock (SQLite serializes them, with the
    default busy timeout).
    """

    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = str(path)
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    def append(self, *, entity_type, entity_id, data, author, message, timestamp, restored_from):
        try:
            payload = json.dumps(data)
        except (TypeError, ValueError) as exc:
            raise RevisionError(
                f"snapshot data is not JSON-serializable for SQLite store: {exc}"
            ) from exc
        stamp = ensure_utc(timestamp)
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._conn.execute(
                    "SELECT high_water FROM spanstack_revision_counters "
                    "WHERE entity_type = ? AND entity_id = ?",
                    (entity_type, entity_id),
                ).fetchone()
                version = (row[0] if row else 0) + 1
                self._conn.execute(
                    "INSERT INTO spanstack_revisions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        entity_type,
                        entity_id,
                        version,
                        payload,
                        author,
                        message,
                        stamp.isoformat(),
                        restored_from,
                    ),
                )
                self._conn.execute(
                    "INSERT INTO spanstack_revision_counters VALUES (?, ?, ?) "
                    "ON CONFLICT(entity_type, entity_id) "
                    "DO UPDATE SET high_water = excluded.high_water",
                    (entity_type, entity_id, version),
                )
                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise
        return Revision(
            entity_type,
            entity_id,
            version,
            copy.deepcopy(data),
            author,
            message,
            stamp,
            restored_from,
        )

    @staticmethod
    def _to_revision(row: sqlite3.Row) -> Revision:
        return Revision(
            entity_type=row["entity_type"],
            entity_id=row["entity_id"],
            version=row["version"],
            data=json.loads(row["data"]),
            author=row["author"],
            message=row["message"],
            timestamp=ensure_utc(datetime.fromisoformat(row["timestamp"])),
            restored_from=row["restored_from"],
        )

    def get(self, entity_type: str, entity_id: str, version: int) -> Revision | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM spanstack_revisions "
                "WHERE entity_type = ? AND entity_id = ? AND version = ?",
                (entity_type, entity_id, version),
            ).fetchone()
        return self._to_revision(row) if row is not None else None

    def latest(self, entity_type: str, entity_id: str) -> Revision | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM spanstack_revisions "
                "WHERE entity_type = ? AND entity_id = ? ORDER BY version DESC LIMIT 1",
                (entity_type, entity_id),
            ).fetchone()
        return self._to_revision(row) if row is not None else None

    def list_revisions(self, entity_type: str, entity_id: str, *, descending: bool = True):
        order = "DESC" if descending else "ASC"
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM spanstack_revisions "
                f"WHERE entity_type = ? AND entity_id = ? ORDER BY version {order}",
                (entity_type, entity_id),
            ).fetchall()
        return [self._to_revision(r) for r in rows]

    def count(self, entity_type: str, entity_id: str) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) FROM spanstack_revisions WHERE entity_type = ? AND entity_id = ?",
                (entity_type, entity_id),
            ).fetchone()
        return int(row[0])

    def entities(self, entity_type: str | None = None) -> list[tuple[str, str]]:
        query = "SELECT DISTINCT entity_type, entity_id FROM spanstack_revisions"
        params: tuple[str, ...] = ()
        if entity_type is not None:
            query += " WHERE entity_type = ?"
            params = (entity_type,)
        with self._lock:
            rows = self._conn.execute(query + " ORDER BY 1, 2", params).fetchall()
        return [(r[0], r[1]) for r in rows]

    def delete(self, entity_type: str, entity_id: str, versions: Iterable[int]) -> int:
        versions = list(versions)
        if not versions:
            return 0
        marks = ", ".join("?" for _ in versions)
        with self._lock:
            cursor = self._conn.execute(
                "DELETE FROM spanstack_revisions WHERE entity_type = ? AND entity_id = ? "
                f"AND version IN ({marks})",
                (entity_type, entity_id, *versions),
            )
            self._conn.commit()
            return cursor.rowcount

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
