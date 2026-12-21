# In-memory log store for Spanstack Studio (levels, sources, filtering).
from __future__ import annotations

import contextlib
import threading
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

LEVELS = ("debug", "info", "warning", "error")


def _now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


class LogStore:
    """Bounded, thread-safe ring of log entries.

    Entries are plain dicts ``{ts, level, source, message}`` (``ts`` is
    ISO-8601 UTC).  Subscribers (sync callables) are notified on append;
    the app layer bridges them onto the ``/ws/events`` stream.
    """

    def __init__(self, max_entries: int = 1000) -> None:
        self.max_entries = max(1, max_entries)
        self._entries: deque[dict[str, Any]] = deque(maxlen=self.max_entries)
        self._lock = threading.Lock()
        self._subscribers: list[Callable[[dict[str, Any]], None]] = []

    def subscribe(self, callback: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            self._subscribers.append(callback)

    def append(self, level: str, source: str, message: str) -> dict[str, Any]:
        entry = {
            "ts": _now_iso(),
            "level": level if level in LEVELS else "info",
            "source": str(source or "studio"),
            "message": str(message),
        }
        with self._lock:
            self._entries.append(entry)
            subscribers = list(self._subscribers)
        for callback in subscribers:
            # A dead subscriber must not break logging.
            with contextlib.suppress(Exception):
                callback(entry)
        return entry

    def info(self, source: str, message: str) -> dict[str, Any]:
        return self.append("info", source, message)

    def warning(self, source: str, message: str) -> dict[str, Any]:
        return self.append("warning", source, message)

    def error(self, source: str, message: str) -> dict[str, Any]:
        return self.append("error", source, message)

    def query(
        self,
        level: str | None = None,
        source: str | None = None,
        q: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """Matching entries, oldest first, capped at the newest ``limit``."""
        with self._lock:
            entries = list(self._entries)
        if level:
            entries = [e for e in entries if e["level"] == level]
        if source:
            entries = [e for e in entries if e["source"] == source]
        if q:
            needle = q.lower()
            entries = [e for e in entries if needle in e["message"].lower()]
        limit = max(1, min(limit, self.max_entries))
        return entries[-limit:]

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)
