"""Event stores: in-memory and SQLite, behind one protocol."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol, Self, runtime_checkable

from .events import Event, ensure_utc
from .utm import UTMParams


@runtime_checkable
class EventStore(Protocol):
    """Persistence interface used by the tracker and the analysis helpers."""

    def add(self, event: Event) -> None: ...

    def add_many(self, events: Iterable[Event]) -> int: ...

    def query(
        self,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        name: str | None = None,
        visitor_id: str | None = None,
    ) -> list[Event]:
        """Events in ``[start, end)``, oldest first."""
        ...

    def count(self) -> int: ...

    def clear(self) -> None: ...


def _in_range(event: Event, start: datetime | None, end: datetime | None) -> bool:
    if start is not None and event.timestamp < ensure_utc(start):
        return False
    return not (end is not None and event.timestamp >= ensure_utc(end))


class InMemoryStore:
    """Process-local store; the default for tests and small deployments."""

    def __init__(self) -> None:
        self._events: list[Event] = []
        self._lock = threading.Lock()

    def add(self, event: Event) -> None:
        with self._lock:
            self._events.append(event)

    def add_many(self, events: Iterable[Event]) -> int:
        batch = list(events)
        with self._lock:
            self._events.extend(batch)
        return len(batch)

    def query(
        self,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        name: str | None = None,
        visitor_id: str | None = None,
    ) -> list[Event]:
        with self._lock:
            snapshot = list(self._events)
        result = [
            event
            for event in snapshot
            if _in_range(event, start, end)
            and (name is None or event.name == name)
            and (visitor_id is None or event.visitor_id == visitor_id)
        ]
        return sorted(result, key=lambda event: event.timestamp)

    def count(self) -> int:
        with self._lock:
            return len(self._events)

    def clear(self) -> None:
        with self._lock:
            self._events.clear()


class SQLiteStore:
    """SQLite-backed store (file path or ``":memory:"``).

    Timestamps are stored as epoch seconds; properties/UTM as JSON. Safe to
    share between threads of one process (writes are serialized).
    """

    def __init__(self, path: str | Path = ":memory:") -> None:
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock, self._conn:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS analytics_events ("
                " event_id TEXT PRIMARY KEY, name TEXT NOT NULL,"
                " visitor_id TEXT NOT NULL, session_id TEXT,"
                " ts REAL NOT NULL, path TEXT, referrer TEXT,"
                " utm TEXT, properties TEXT NOT NULL, ip TEXT)"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_analytics_ts ON analytics_events (ts)"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_analytics_visitor"
                " ON analytics_events (visitor_id, ts)"
            )

    def add(self, event: Event) -> None:
        self.add_many([event])

    def add_many(self, events: Iterable[Event]) -> int:
        rows = [
            (
                event.event_id,
                event.name,
                event.visitor_id,
                event.session_id,
                event.timestamp.timestamp(),
                event.path,
                event.referrer,
                json.dumps(event.utm.to_dict()) if event.utm else None,
                json.dumps(dict(event.properties)),
                event.ip,
            )
            for event in events
        ]
        with self._lock, self._conn:
            self._conn.executemany(
                "INSERT OR REPLACE INTO analytics_events VALUES (?,?,?,?,?,?,?,?,?,?)", rows
            )
        return len(rows)

    def query(
        self,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        name: str | None = None,
        visitor_id: str | None = None,
    ) -> list[Event]:
        clauses: list[str] = []
        params: list[object] = []
        if start is not None:
            clauses.append("ts >= ?")
            params.append(ensure_utc(start).timestamp())
        if end is not None:
            clauses.append("ts < ?")
            params.append(ensure_utc(end).timestamp())
        if name is not None:
            clauses.append("name = ?")
            params.append(name)
        if visitor_id is not None:
            clauses.append("visitor_id = ?")
            params.append(visitor_id)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM analytics_events{where} ORDER BY ts, event_id", params
            ).fetchall()
        return [
            Event(
                name=row["name"],
                visitor_id=row["visitor_id"],
                timestamp=datetime.fromtimestamp(row["ts"], tz=UTC),
                event_id=row["event_id"],
                session_id=row["session_id"],
                path=row["path"],
                referrer=row["referrer"],
                utm=UTMParams.from_dict(json.loads(row["utm"])) if row["utm"] else None,
                properties=json.loads(row["properties"]),
                ip=row["ip"],
            )
            for row in rows
        ]

    def count(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) FROM analytics_events").fetchone()
        return int(row[0])

    def clear(self) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM analytics_events")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
