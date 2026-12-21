"""Data model for captured error events and grouped issues."""

from __future__ import annotations

import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class IssueStatus(StrEnum):
    UNRESOLVED = "unresolved"
    RESOLVED = "resolved"
    IGNORED = "ignored"


@dataclass
class Breadcrumb:
    message: str
    category: str = "default"
    level: str = "info"
    timestamp: float = field(default_factory=time.time)
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "message": self.message,
            "category": self.category,
            "level": self.level,
            "timestamp": self.timestamp,
            "data": dict(self.data),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Breadcrumb:
        return cls(
            message=str(raw.get("message", "")),
            category=str(raw.get("category", "default")),
            level=str(raw.get("level", "info")),
            timestamp=float(raw.get("timestamp", 0.0)),
            data=dict(raw.get("data") or {}),
        )


class BreadcrumbBuffer:
    """Thread-safe ring buffer: oldest breadcrumbs drop past ``maxlen``."""

    def __init__(self, maxlen: int = 100) -> None:
        if maxlen < 1:
            raise ValueError("maxlen must be >= 1")
        self._items: deque[Breadcrumb] = deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def add(
        self,
        message: str,
        *,
        category: str = "default",
        level: str = "info",
        data: dict[str, Any] | None = None,
        timestamp: float | None = None,
    ) -> Breadcrumb:
        crumb = Breadcrumb(
            message=message,
            category=category,
            level=level,
            timestamp=time.time() if timestamp is None else timestamp,
            data=dict(data or {}),
        )
        with self._lock:
            self._items.append(crumb)
        return crumb

    def snapshot(self) -> list[Breadcrumb]:
        with self._lock:
            return list(self._items)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)


@dataclass
class Frame:
    filename: str
    function: str
    lineno: int | None = None
    module: str | None = None
    context_line: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "filename": self.filename,
            "function": self.function,
            "lineno": self.lineno,
            "module": self.module,
            "context_line": self.context_line,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Frame:
        lineno = raw.get("lineno")
        return cls(
            filename=str(raw.get("filename", "")),
            function=str(raw.get("function", "")),
            lineno=int(lineno) if isinstance(lineno, int) else None,
            module=str(raw["module"]) if raw.get("module") else None,
            context_line=str(raw["context_line"]) if raw.get("context_line") else None,
        )


@dataclass
class ErrorEvent:
    exception_type: str
    message: str
    fingerprint: str
    event_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    timestamp: float = field(default_factory=time.time)
    level: str = "error"
    release: str | None = None
    environment: str | None = None
    frames: list[Frame] = field(default_factory=list)
    tags: dict[str, str] = field(default_factory=dict)
    user: dict[str, Any] | None = None
    context: dict[str, Any] = field(default_factory=dict)
    breadcrumbs: list[Breadcrumb] = field(default_factory=list)
    issue_id: str | None = None
    is_regression: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "timestamp": self.timestamp,
            "exception_type": self.exception_type,
            "message": self.message,
            "level": self.level,
            "release": self.release,
            "environment": self.environment,
            "fingerprint": self.fingerprint,
            "issue_id": self.issue_id,
            "is_regression": self.is_regression,
            "frames": [f.to_dict() for f in self.frames],
            "tags": dict(self.tags),
            "user": self.user,
            "context": dict(self.context),
            "breadcrumbs": [b.to_dict() for b in self.breadcrumbs],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ErrorEvent:
        return cls(
            exception_type=str(raw.get("exception_type", "Error")),
            message=str(raw.get("message", "")),
            fingerprint=str(raw.get("fingerprint", "")),
            event_id=str(raw.get("event_id") or uuid.uuid4().hex),
            timestamp=float(raw.get("timestamp", 0.0)),
            level=str(raw.get("level", "error")),
            release=str(raw["release"]) if raw.get("release") else None,
            environment=str(raw["environment"]) if raw.get("environment") else None,
            frames=[Frame.from_dict(f) for f in raw.get("frames") or []],
            tags={str(k): str(v) for k, v in dict(raw.get("tags") or {}).items()},
            user=dict(raw["user"]) if isinstance(raw.get("user"), dict) else None,
            context=dict(raw.get("context") or {}),
            breadcrumbs=[Breadcrumb.from_dict(b) for b in raw.get("breadcrumbs") or []],
            issue_id=str(raw["issue_id"]) if raw.get("issue_id") else None,
            is_regression=bool(raw.get("is_regression", False)),
        )


@dataclass
class Issue:
    fingerprint: str
    title: str
    exception_type: str
    issue_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    status: IssueStatus = IssueStatus.UNRESOLVED
    count: int = 0
    first_seen: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    releases: list[str] = field(default_factory=list)
    last_event_id: str | None = None
    resolved_at: float | None = None
    resolved_in_release: str | None = None
    regression_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "issue_id": self.issue_id,
            "fingerprint": self.fingerprint,
            "title": self.title,
            "exception_type": self.exception_type,
            "status": self.status.value,
            "count": self.count,
            "first_seen": self.first_seen,
            "last_seen": self.last_seen,
            "releases": list(self.releases),
            "last_event_id": self.last_event_id,
            "resolved_at": self.resolved_at,
            "resolved_in_release": self.resolved_in_release,
            "regression_count": self.regression_count,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Issue:
        return cls(
            fingerprint=str(raw.get("fingerprint", "")),
            title=str(raw.get("title", "")),
            exception_type=str(raw.get("exception_type", "Error")),
            issue_id=str(raw.get("issue_id") or uuid.uuid4().hex),
            status=IssueStatus(str(raw.get("status", "unresolved"))),
            count=int(raw.get("count", 0)),
            first_seen=float(raw.get("first_seen", 0.0)),
            last_seen=float(raw.get("last_seen", 0.0)),
            releases=[str(r) for r in raw.get("releases") or []],
            last_event_id=str(raw["last_event_id"]) if raw.get("last_event_id") else None,
            resolved_at=float(raw["resolved_at"]) if raw.get("resolved_at") else None,
            resolved_in_release=(
                str(raw["resolved_in_release"]) if raw.get("resolved_in_release") else None
            ),
            regression_count=int(raw.get("regression_count", 0)),
        )


@dataclass
class Alert:
    """Passed to callable alert hooks; ``kind`` is new_issue/spike/regression."""

    kind: str
    issue: Issue
    event: ErrorEvent
