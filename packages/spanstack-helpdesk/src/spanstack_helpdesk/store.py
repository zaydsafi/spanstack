"""SQLite persistence for the helpdesk (stdlib ``sqlite3``).

Stores one JSON snapshot of the whole
:class:`~spanstack_helpdesk.core.Helpdesk` state per name, following the
sibling-package store pattern::

    store = SqliteHelpdeskStore("helpdesk.sqlite3")
    store.save(desk)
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

from spanstack_helpdesk.core import Helpdesk, HelpdeskError

__all__ = ["SqliteHelpdeskStore"]

_TABLE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class SqliteHelpdeskStore:
    """Save/load whole-helpdesk snapshots in one SQLite table."""

    def __init__(self, path: str | Path = ":memory:", *, table: str = "helpdesk_state") -> None:
        if not _TABLE_RE.match(table):
            raise HelpdeskError(f"invalid table name {table!r}")
        self.path = str(path)
        self.table = table
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        with self._lock, self._conn:
            self._conn.execute(
                f"CREATE TABLE IF NOT EXISTS {table} (name TEXT PRIMARY KEY, state TEXT NOT NULL)"
            )

    def save(self, desk: Helpdesk, *, name: str = "default") -> Helpdesk:
        try:
            state = json.dumps(desk.to_dict())
        except (TypeError, ValueError) as exc:
            raise HelpdeskError(f"helpdesk state is not JSON-serializable: {exc}") from exc
        with self._lock, self._conn:
            self._conn.execute(
                f"INSERT INTO {self.table} (name, state) VALUES (?, ?) "
                "ON CONFLICT(name) DO UPDATE SET state=excluded.state",
                (name, state),
            )
        return desk

    def load(
        self, *, name: str = "default", clock: Callable[[], datetime] | None = None
    ) -> Helpdesk | None:
        with self._lock:
            row = self._conn.execute(
                f"SELECT state FROM {self.table} WHERE name = ?", (name,)
            ).fetchone()
        if row is None:
            return None
        kwargs = {"clock": clock} if clock is not None else {}
        return Helpdesk.from_dict(json.loads(row[0]), **kwargs)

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
