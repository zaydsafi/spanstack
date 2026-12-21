"""Audit log entries and stores for admin mutations."""

from __future__ import annotations

import builtins
import datetime
import threading
from dataclasses import dataclass
from dataclasses import field as dc_field
from typing import Any, Protocol


@dataclass
class AuditEntry:
    action: str  # create | update | delete | bulk:<name> | permission_denied
    resource: str
    record_id: Any = None
    user: str = ""
    details: dict[str, Any] = dc_field(default_factory=dict)
    timestamp: str = dc_field(
        default_factory=lambda: datetime.datetime.now(datetime.UTC).isoformat()
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "resource": self.resource,
            "record_id": self.record_id,
            "user": self.user,
            "details": dict(self.details),
            "timestamp": self.timestamp,
        }


class AuditStore(Protocol):
    def append(self, entry: AuditEntry) -> None: ...

    def list(self, *, limit: int | None = None) -> list[AuditEntry]: ...


class InMemoryAuditStore:
    """Append-only in-memory audit store (newest last)."""

    def __init__(self) -> None:
        self._entries: list[AuditEntry] = []
        self._lock = threading.Lock()

    def append(self, entry: AuditEntry) -> None:
        with self._lock:
            self._entries.append(entry)

    def list(self, *, limit: int | None = None) -> list[AuditEntry]:
        entries = list(self._entries)
        return entries[-limit:] if limit is not None else entries

    def recent(self, limit: int = 10) -> builtins.list[AuditEntry]:
        """Most recent entries first."""
        return list(reversed(self.list(limit=limit)))

    def __len__(self) -> int:
        return len(self._entries)
