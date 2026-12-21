"""SQLite persistence for the LMS (stdlib ``sqlite3``).

Stores one JSON snapshot of the whole :class:`~spanstack_lms.core.Lms`
state per name, following the sibling-package store pattern::

    store = SqliteLmsStore("lms.sqlite3")
    store.save(lms)
    restored = store.load()
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from spanstack_lms.core import Lms, LmsError

__all__ = ["SqliteLmsStore"]

_TABLE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class SqliteLmsStore:
    """Save/load whole-LMS snapshots in one SQLite table."""

    def __init__(self, path: str | Path = ":memory:", *, table: str = "lms_state") -> None:
        if not _TABLE_RE.match(table):
            raise LmsError(f"invalid table name {table!r}")
        self.path = str(path)
        self.table = table
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        with self._lock, self._conn:
            self._conn.execute(
                f"CREATE TABLE IF NOT EXISTS {table} (name TEXT PRIMARY KEY, state TEXT NOT NULL)"
            )

    def save(self, lms: Lms, *, name: str = "default") -> Lms:
        try:
            state = json.dumps(lms.to_dict())
        except (TypeError, ValueError) as exc:
            raise LmsError(f"LMS state is not JSON-serializable: {exc}") from exc
        with self._lock, self._conn:
            self._conn.execute(
                f"INSERT INTO {self.table} (name, state) VALUES (?, ?) "
                "ON CONFLICT(name) DO UPDATE SET state=excluded.state",
                (name, state),
            )
        return lms

    def load(
        self,
        *,
        name: str = "default",
        clock: Callable[[], datetime] | None = None,
        secret: str = "spanstack-lms",
    ) -> Lms | None:
        with self._lock:
            row = self._conn.execute(
                f"SELECT state FROM {self.table} WHERE name = ?", (name,)
            ).fetchone()
        if row is None:
            return None
        kwargs: dict[str, Any] = {"secret": secret}
        if clock is not None:
            kwargs["clock"] = clock
        return Lms.from_dict(json.loads(row[0]), **kwargs)

    def exists(self, *, name: str = "default") -> bool:
        with self._lock:
            row = self._conn.execute(
                f"SELECT 1 FROM {self.table} WHERE name = ?", (name,)
            ).fetchone()
        return row is not None

    def delete(self, *, name: str = "default") -> bool:
        with self._lock, self._conn:
            cursor = self._conn.execute(f"DELETE FROM {self.table} WHERE name = ?", (name,))
        return cursor.rowcount > 0

    def list_names(self) -> list[str]:
        with self._lock:
            rows = self._conn.execute(f"SELECT name FROM {self.table} ORDER BY name").fetchall()
        return [row[0] for row in rows]

    def close(self) -> None:
        with self._lock:
            self._conn.close()
