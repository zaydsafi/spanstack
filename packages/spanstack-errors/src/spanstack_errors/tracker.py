"""ErrorTracker: capture, grouping, lifecycle, alert hooks."""

from __future__ import annotations

import threading
import time
import traceback
from collections import defaultdict, deque
from collections.abc import Callable, Iterable
from types import TracebackType
from typing import Any, Protocol

from .fingerprint import fingerprint_for, normalize_message
from .models import Alert, BreadcrumbBuffer, ErrorEvent, Frame, Issue, IssueStatus
from .store import ErrorStore, InMemoryStore, IssueNotFoundError

ExcInfo = tuple[type[BaseException], BaseException, TracebackType | None]


class AlertHook(Protocol):
    """Object-style hook; implement any subset — missing methods are skipped."""

    def on_new_issue(self, alert: Alert) -> None: ...
    def on_spike(self, alert: Alert) -> None: ...
    def on_regression(self, alert: Alert) -> None: ...


Hook = AlertHook | Callable[[Alert], None]


class ErrorTracker:
    """Capture exceptions/messages into grouped issues.

    Alert hooks are callables taking an :class:`Alert`, or objects with
    ``on_new_issue`` / ``on_spike`` / ``on_regression`` methods. Hook
    exceptions are swallowed: alerting must never break the host app.
    A spike fires when ``spike_threshold`` events for one issue land inside
    ``spike_window_seconds`` (once per crossing, then the window restarts).
    """

    def __init__(
        self,
        store: ErrorStore | None = None,
        *,
        release: str | None = None,
        environment: str | None = None,
        alert_hooks: Iterable[Hook] = (),
        spike_threshold: int | None = None,
        spike_window_seconds: float = 300.0,
        breadcrumb_capacity: int = 100,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if spike_threshold is not None and spike_threshold < 2:
            raise ValueError("spike_threshold must be >= 2")
        self.store: ErrorStore = store if store is not None else InMemoryStore()
        self.release = release
        self.environment = environment
        self.breadcrumbs = BreadcrumbBuffer(breadcrumb_capacity)
        self._hooks = list(alert_hooks)
        self._spike_threshold = spike_threshold
        self._spike_window = spike_window_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._user: dict[str, Any] | None = None
        self._tags: dict[str, str] = {}
        self._context: dict[str, Any] = {}
        self._recent: dict[str, deque[float]] = defaultdict(deque)

    # -- scope -------------------------------------------------------------
    def set_user(self, user: dict[str, Any] | None) -> None:
        self._user = dict(user) if user else None

    def set_tag(self, key: str, value: str) -> None:
        self._tags[key] = value

    def set_context(self, key: str, value: Any) -> None:
        self._context[key] = value

    def add_breadcrumb(
        self,
        message: str,
        *,
        category: str = "default",
        level: str = "info",
        data: dict[str, Any] | None = None,
    ) -> None:
        self.breadcrumbs.add(message, category=category, level=level, data=data)

    def add_alert_hook(self, hook: Hook) -> None:
        self._hooks.append(hook)

    # -- capture -----------------------------------------------------------
    def capture_exception(
        self,
        exc: BaseException | None = None,
        *,
        exc_info: ExcInfo | None = None,
        level: str = "error",
        release: str | None = None,
        tags: dict[str, str] | None = None,
        user: dict[str, Any] | None = None,
        context: dict[str, Any] | None = None,
        fingerprint: str | None = None,
    ) -> ErrorEvent:
        if exc_info is None:
            if exc is None:
                raise ValueError("pass exc or exc_info")
            exc_info = (type(exc), exc, exc.__traceback__)
        exc_type, value, tb = exc_info
        frames = [
            Frame(
                filename=f.filename,
                function=f.name,
                lineno=f.lineno,
                context_line=(f.line or "").strip() or None,
            )
            for f in traceback.extract_tb(tb)
        ]
        return self._record(
            exception_type=f"{exc_type.__module__}.{exc_type.__qualname__}",
            message=str(value),
            frames=frames,
            level=level,
            release=release,
            tags=tags,
            user=user,
            context=context,
            custom_fingerprint=fingerprint,
        )

    def capture_message(
        self,
        message: str,
        *,
        level: str = "info",
        release: str | None = None,
        tags: dict[str, str] | None = None,
        user: dict[str, Any] | None = None,
        context: dict[str, Any] | None = None,
        fingerprint: str | None = None,
    ) -> ErrorEvent:
        return self._record(
            exception_type="Message",
            message=message,
            frames=[],
            level=level,
            release=release,
            tags=tags,
            user=user,
            context=context,
            custom_fingerprint=fingerprint,
        )

    def capture_event_dict(self, raw: dict[str, Any]) -> ErrorEvent:
        """Record an already-parsed event dict (used by Sentry ingest)."""
        event = ErrorEvent.from_dict(raw)
        if not event.fingerprint:
            event.fingerprint = fingerprint_for(event.exception_type, event.message, event.frames)
        return self._store_event(event)

    def _record(
        self,
        *,
        exception_type: str,
        message: str,
        frames: list[Frame],
        level: str,
        release: str | None,
        tags: dict[str, str] | None,
        user: dict[str, Any] | None,
        context: dict[str, Any] | None,
        custom_fingerprint: str | None,
    ) -> ErrorEvent:
        event = ErrorEvent(
            exception_type=exception_type,
            message=message,
            fingerprint=fingerprint_for(exception_type, message, frames, custom=custom_fingerprint),
            timestamp=self._clock(),
            level=level,
            release=release if release is not None else self.release,
            environment=self.environment,
            frames=frames,
            tags={**self._tags, **(tags or {})},
            user=dict(user) if user is not None else self._user,
            context={**self._context, **(context or {})},
            breadcrumbs=self.breadcrumbs.snapshot(),
        )
        return self._store_event(event)

    def _store_event(self, event: ErrorEvent) -> ErrorEvent:
        alerts: list[Alert] = []
        with self._lock:
            issue = self.store.get_issue_by_fingerprint(event.fingerprint)
            is_new = issue is None
            if issue is None:
                issue = Issue(
                    fingerprint=event.fingerprint,
                    title=f"{event.exception_type}: {normalize_message(event.message)}",
                    exception_type=event.exception_type,
                    first_seen=event.timestamp,
                    last_seen=event.timestamp,
                )
            was_resolved = issue.status == IssueStatus.RESOLVED
            issue.count += 1
            issue.last_seen = max(issue.last_seen, event.timestamp)
            issue.first_seen = min(issue.first_seen, event.timestamp)
            issue.last_event_id = event.event_id
            if event.release and event.release not in issue.releases:
                issue.releases.append(event.release)
            if was_resolved:
                # Regression: a resolved issue seen again reopens.
                issue.status = IssueStatus.UNRESOLVED
                issue.regression_count += 1
                issue.resolved_at = None
                event.is_regression = True
            event.issue_id = issue.issue_id
            self.store.put_issue(issue)
            self.store.add_event(event)
            if is_new:
                alerts.append(Alert("new_issue", issue, event))
            elif was_resolved:
                alerts.append(Alert("regression", issue, event))
            if issue.status != IssueStatus.IGNORED and self._spike_hit(event):
                alerts.append(Alert("spike", issue, event))
        for alert in alerts:
            self._dispatch(alert)
        return event

    def _spike_hit(self, event: ErrorEvent) -> bool:
        if self._spike_threshold is None:
            return False
        window = self._recent[event.fingerprint]
        window.append(event.timestamp)
        cutoff = event.timestamp - self._spike_window
        while window and window[0] < cutoff:
            window.popleft()
        if len(window) >= self._spike_threshold:
            window.clear()  # restart so the next spike needs a fresh burst
            return True
        return False

    def _dispatch(self, alert: Alert) -> None:
        for hook in self._hooks:
            try:
                method = getattr(hook, f"on_{alert.kind}", None)
                if callable(method):
                    method(alert)
                elif callable(hook):
                    hook(alert)
            except Exception:  # noqa: BLE001, S112 - alerting must not break the app
                continue

    # -- lifecycle / queries -------------------------------------------------
    def _transition(self, issue_id: str, status: IssueStatus, release: str | None = None) -> Issue:
        with self._lock:
            issue = self.store.get_issue(issue_id)
            if issue is None:
                raise IssueNotFoundError(issue_id)
            issue.status = status
            if status == IssueStatus.RESOLVED:
                issue.resolved_at = self._clock()
                issue.resolved_in_release = release if release is not None else self.release
            self.store.put_issue(issue)
            return issue

    def resolve_issue(self, issue_id: str, *, release: str | None = None) -> Issue:
        return self._transition(issue_id, IssueStatus.RESOLVED, release)

    def ignore_issue(self, issue_id: str) -> Issue:
        return self._transition(issue_id, IssueStatus.IGNORED)

    def reopen_issue(self, issue_id: str) -> Issue:
        return self._transition(issue_id, IssueStatus.UNRESOLVED)

    def get_issue(self, issue_id: str) -> Issue | None:
        return self.store.get_issue(issue_id)

    def list_issues(self, status: IssueStatus | None = None) -> list[Issue]:
        return self.store.list_issues(status)

    def list_events(self, issue_id: str | None = None, *, limit: int = 100) -> list[ErrorEvent]:
        return self.store.list_events(issue_id, limit=limit)
