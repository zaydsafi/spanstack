"""Timeout-based sessionization of an event stream."""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from .errors import InvalidEventError
from .events import Event

DEFAULT_SESSION_TIMEOUT = timedelta(minutes=30)


@dataclass(frozen=True)
class Session:
    """A run of one visitor's events with no gap larger than the timeout."""

    session_id: str
    visitor_id: str
    started_at: datetime
    ended_at: datetime
    events: tuple[Event, ...]

    @property
    def event_count(self) -> int:
        return len(self.events)

    @property
    def pageviews(self) -> int:
        return sum(1 for event in self.events if event.is_pageview)

    @property
    def duration_seconds(self) -> float:
        return (self.ended_at - self.started_at).total_seconds()

    @property
    def entry_path(self) -> str | None:
        return self.events[0].path if self.events else None

    @property
    def exit_path(self) -> str | None:
        return self.events[-1].path if self.events else None

    @property
    def is_bounce(self) -> bool:
        """Single-event session (the classic bounce definition)."""
        return len(self.events) == 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "visitor_id": self.visitor_id,
            "started_at": self.started_at.isoformat(),
            "ended_at": self.ended_at.isoformat(),
            "event_count": self.event_count,
            "pageviews": self.pageviews,
            "duration_seconds": self.duration_seconds,
            "entry_path": self.entry_path,
            "exit_path": self.exit_path,
            "is_bounce": self.is_bounce,
        }


def _timeout_seconds(timeout: timedelta | float) -> float:
    seconds = timeout.total_seconds() if isinstance(timeout, timedelta) else float(timeout)
    if seconds <= 0:
        raise InvalidEventError("session timeout must be positive")
    return seconds


def sessionize(
    events: Iterable[Event], *, timeout: timedelta | float = DEFAULT_SESSION_TIMEOUT
) -> list[Session]:
    """Group events into per-visitor sessions split on inactivity gaps.

    A gap strictly greater than ``timeout`` (default 30 minutes) starts a new
    session; a gap exactly equal to the timeout continues the current one.
    Stored ``session_id`` values are ignored — sessions are recomputed from
    timestamps, so this also works on imported/historical events. Sessions
    are returned ordered by start time; ids are derived deterministically
    from visitor + start so re-running gives the same ids.
    """
    gap_limit = _timeout_seconds(timeout)
    by_visitor: dict[str, list[Event]] = defaultdict(list)
    for event in events:
        by_visitor[event.visitor_id].append(event)

    sessions: list[Session] = []
    for visitor_id, visitor_events in by_visitor.items():
        ordered = sorted(visitor_events, key=lambda event: event.timestamp)
        current: list[Event] = [ordered[0]]
        for event in ordered[1:]:
            gap = (event.timestamp - current[-1].timestamp).total_seconds()
            if gap > gap_limit:
                sessions.append(_make_session(visitor_id, current))
                current = [event]
            else:
                current.append(event)
        sessions.append(_make_session(visitor_id, current))
    return sorted(sessions, key=lambda session: (session.started_at, session.visitor_id))


def _make_session(visitor_id: str, events: list[Event]) -> Session:
    started = events[0].timestamp
    session_id = uuid.uuid5(uuid.NAMESPACE_URL, f"{visitor_id}|{started.isoformat()}").hex
    return Session(
        session_id=session_id,
        visitor_id=visitor_id,
        started_at=started,
        ended_at=events[-1].timestamp,
        events=tuple(events),
    )


class SessionTracker:
    """Incremental session assignment for live tracking.

    Remembers each visitor's current session and last activity in memory; a
    new session id is minted when the inactivity gap exceeds the timeout.
    State is process-local: after a restart, returning visitors start a new
    session (use :func:`sessionize` over stored events to recompute).
    """

    def __init__(self, timeout: timedelta | float = DEFAULT_SESSION_TIMEOUT) -> None:
        self._gap_limit = _timeout_seconds(timeout)
        self._state: dict[str, tuple[str, datetime]] = {}

    def assign(self, visitor_id: str, at: datetime) -> str:
        """Return the session id for ``visitor_id`` active at ``at``."""
        existing = self._state.get(visitor_id)
        if existing is None or (at - existing[1]).total_seconds() > self._gap_limit:
            session_id = uuid.uuid4().hex
            self._state[visitor_id] = (session_id, at)
            return session_id
        session_id, last_seen = existing
        self._state[visitor_id] = (session_id, max(last_seen, at))
        return session_id

    def forget(self, visitor_id: str) -> None:
        self._state.pop(visitor_id, None)
