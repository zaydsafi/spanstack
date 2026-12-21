"""The :class:`Analytics` facade: track events, query aggregates."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlparse

from .analysis import (
    Bucket,
    CohortResult,
    Dashboard,
    FunnelResult,
    FunnelStep,
    Period,
    TimeBucket,
    dashboard,
    funnel,
    retention_cohorts,
    timeseries,
)
from .errors import InvalidEventError
from .events import PAGEVIEW, Event, ensure_utc
from .privacy import PrivacyConfig
from .sessions import DEFAULT_SESSION_TIMEOUT, Session, SessionTracker, sessionize
from .store import EventStore, InMemoryStore
from .utm import UTMParams, parse_utm


class Analytics:
    """Privacy-aware event tracking on top of an :class:`EventStore`.

    ```python
    analytics = Analytics(SQLiteStore("analytics.db"))
    analytics.track_pageview("/pricing", visitor_id="u-123", ip="203.0.113.87")
    analytics.track("signup", visitor_id="u-123")
    analytics.dashboard().top_pages
    ```

    Visitor identity: pass ``visitor_id`` (e.g. from your own cookie), or
    enable cookieless mode in :class:`PrivacyConfig` and pass ``ip`` +
    ``user_agent`` — a rotating hash is derived and neither raw value is
    stored. DNT: pass the request's ``DNT`` header as ``dnt``; when the
    config respects it, tracking is skipped and ``None`` is returned.
    """

    def __init__(
        self,
        store: EventStore | None = None,
        *,
        privacy: PrivacyConfig | None = None,
        session_timeout: timedelta | float = DEFAULT_SESSION_TIMEOUT,
    ) -> None:
        self.store: EventStore = store if store is not None else InMemoryStore()
        self.privacy = privacy if privacy is not None else PrivacyConfig()
        self.session_timeout = session_timeout
        self._sessions = SessionTracker(session_timeout)

    # -- tracking ---------------------------------------------------------

    def track(
        self,
        name: str,
        *,
        visitor_id: str | None = None,
        timestamp: datetime | None = None,
        path: str | None = None,
        url: str | None = None,
        referrer: str | None = None,
        utm: UTMParams | Mapping[str, Any] | None = None,
        properties: Mapping[str, Any] | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
        dnt: str | bool | None = None,
    ) -> Event | None:
        """Record one event; returns it, or ``None`` if DNT blocked tracking.

        ``url`` is a convenience: its path and ``utm_*`` parameters are
        extracted (explicit ``path``/``utm`` win). Session ids are assigned
        by inactivity timeout.
        """
        if not self.privacy.should_track(dnt):
            return None
        moment = ensure_utc(timestamp) if timestamp is not None else datetime.now(UTC)
        resolved_visitor = self._resolve_visitor(visitor_id, ip, user_agent, moment)
        if url is not None:
            if path is None:
                path = urlparse(url).path or "/"
            if utm is None:
                utm = parse_utm(url)
        utm_params = utm if isinstance(utm, UTMParams) else UTMParams.from_dict(utm)
        event = Event(
            name=name,
            visitor_id=resolved_visitor,
            session_id=None,  # filled below, once the timestamp is final
            path=path,
            referrer=referrer,
            utm=utm_params,
            properties=dict(properties or {}),
            timestamp=moment,
            ip=None if self.privacy.cookieless else self.privacy.process_ip(ip),
        )
        session_id = self._sessions.assign(resolved_visitor, event.timestamp)
        event = replace(event, session_id=session_id)
        self.store.add(event)
        return event

    def track_pageview(self, path: str, **kwargs: Any) -> Event | None:
        """Record a pageview for ``path`` (same options as :meth:`track`)."""
        return self.track(PAGEVIEW, path=path, **kwargs)

    def _resolve_visitor(
        self,
        visitor_id: str | None,
        ip: str | None,
        user_agent: str | None,
        moment: datetime | None,
    ) -> str:
        if visitor_id:
            return str(visitor_id)
        if self.privacy.cookieless:
            if not ip or not user_agent:
                raise InvalidEventError(
                    "cookieless mode needs ip and user_agent to derive a visitor id"
                )
            return self.privacy.visitor_id_for(ip, user_agent, at=moment)
        raise InvalidEventError("visitor_id is required (or enable cookieless mode)")

    # -- queries ----------------------------------------------------------

    def events(
        self,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        name: str | None = None,
        visitor_id: str | None = None,
    ) -> list[Event]:
        return self.store.query(start=start, end=end, name=name, visitor_id=visitor_id)

    def sessions(
        self, *, start: datetime | None = None, end: datetime | None = None
    ) -> list[Session]:
        """Sessions recomputed from stored events (timeout-based)."""
        return sessionize(self.events(start=start, end=end), timeout=self.session_timeout)

    def dashboard(
        self,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        top_limit: int = 10,
    ) -> Dashboard:
        return dashboard(
            self.events(start=start, end=end),
            top_limit=top_limit,
            session_timeout=self.session_timeout,
        )

    def timeseries(
        self,
        *,
        bucket: Bucket = "day",
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[TimeBucket]:
        return timeseries(self.events(start=start, end=end), bucket=bucket, start=start, end=end)

    def funnel(
        self,
        steps: list[str | FunnelStep],
        *,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> FunnelResult:
        return funnel(self.events(start=start, end=end), steps)

    def retention(
        self,
        *,
        period: Period = "week",
        max_offset: int | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[CohortResult]:
        return retention_cohorts(
            self.events(start=start, end=end), period=period, max_offset=max_offset
        )
