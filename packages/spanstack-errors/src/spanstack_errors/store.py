"""Issue/event stores: in-memory and SQLite (JSON payload + indexed columns)."""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Protocol

from .models import ErrorEvent, Issue, IssueStatus


class IssueNotFoundError(LookupError):
    pass


class ErrorStore(Protocol):
    def get_issue_by_fingerprint(self, fingerprint: str) -> Issue | None: ...
    def get_issue(self, issue_id: str) -> Issue | None: ...
    def put_issue(self, issue: Issue) -> None: ...
    def list_issues(self, status: IssueStatus | None = None) -> list[Issue]: ...
    def add_event(self, event: ErrorEvent) -> None: ...
    def list_events(self, issue_id: str | None = None, *, limit: int = 100) -> list[ErrorEvent]: ...
    def close(self) -> None: ...


class InMemoryStore:
    def __init__(self) -> None:
        self._issues: dict[str, Issue] = {}
        self._by_fingerprint: dict[str, str] = {}
        self._events: list[ErrorEvent] = []
        self._lock = threading.Lock()

    def get_issue_by_fingerprint(self, fingerprint: str) -> Issue | None:
        with self._lock:
            issue_id = self._by_fingerprint.get(fingerprint)
            issue = self._issues.get(issue_id) if issue_id else None
            return Issue.from_dict(issue.to_dict()) if issue else None

    def get_issue(self, issue_id: str) -> Issue | None:
        with self._lock:
            issue = self._issues.get(issue_id)
            return Issue.from_dict(issue.to_dict()) if issue else None

    def put_issue(self, issue: Issue) -> None:
        with self._lock:
            self._issues[issue.issue_id] = Issue.from_dict(issue.to_dict())
            self._by_fingerprint[issue.fingerprint] = issue.issue_id

    def list_issues(self, status: IssueStatus | None = None) -> list[Issue]:
        with self._lock:
            issues = [Issue.from_dict(i.to_dict()) for i in self._issues.values()]
        if status is not None:
            issues = [i for i in issues if i.status == status]
        return sorted(issues, key=lambda i: i.last_seen, reverse=True)

    def add_event(self, event: ErrorEvent) -> None:
        with self._lock:
            self._events.append(ErrorEvent.from_dict(event.to_dict()))

    def list_events(self, issue_id: str | None = None, *, limit: int = 100) -> list[ErrorEvent]:
        with self._lock:
            events = [ErrorEvent.from_dict(e.to_dict()) for e in self._events]
        if issue_id is not None:
            events = [e for e in events if e.issue_id == issue_id]
        events.sort(key=lambda e: e.timestamp, reverse=True)
        return events[:limit]

    def close(self) -> None:
        return None


class SQLiteStore:
    """Durable store. One connection guarded by a lock; safe to share in-process."""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock, self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS issues (
                    issue_id TEXT PRIMARY KEY,
                    fingerprint TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL,
                    last_seen REAL NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS events (
                    event_id TEXT PRIMARY KEY,
                    issue_id TEXT,
                    fingerprint TEXT NOT NULL,
                    timestamp REAL NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_events_issue ON events(issue_id, timestamp);
                """
            )

    def get_issue_by_fingerprint(self, fingerprint: str) -> Issue | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload FROM issues WHERE fingerprint = ?", (fingerprint,)
            ).fetchone()
        return Issue.from_dict(json.loads(row["payload"])) if row else None

    def get_issue(self, issue_id: str) -> Issue | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload FROM issues WHERE issue_id = ?", (issue_id,)
            ).fetchone()
        return Issue.from_dict(json.loads(row["payload"])) if row else None

    def put_issue(self, issue: Issue) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO issues VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(issue_id) DO UPDATE SET fingerprint=excluded.fingerprint, "
                "status=excluded.status, last_seen=excluded.last_seen, payload=excluded.payload",
                (
                    issue.issue_id,
                    issue.fingerprint,
                    issue.status.value,
                    issue.last_seen,
                    json.dumps(issue.to_dict()),
                ),
            )

    def list_issues(self, status: IssueStatus | None = None) -> list[Issue]:
        sql = "SELECT payload FROM issues"
        params: tuple[str, ...] = ()
        if status is not None:
            sql += " WHERE status = ?"
            params = (status.value,)
        sql += " ORDER BY last_seen DESC"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [Issue.from_dict(json.loads(r["payload"])) for r in rows]

    def add_event(self, event: ErrorEvent) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO events VALUES (?, ?, ?, ?, ?)",
                (
                    event.event_id,
                    event.issue_id,
                    event.fingerprint,
                    event.timestamp,
                    json.dumps(event.to_dict()),
                ),
            )

    def list_events(self, issue_id: str | None = None, *, limit: int = 100) -> list[ErrorEvent]:
        sql = "SELECT payload FROM events"
        params: list[object] = []
        if issue_id is not None:
            sql += " WHERE issue_id = ?"
            params.append(issue_id)
        sql += " ORDER BY timestamp DESC LIMIT ?"
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [ErrorEvent.from_dict(json.loads(r["payload"])) for r in rows]

    def close(self) -> None:
        with self._lock:
            self._conn.close()
