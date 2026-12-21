"""Spanstack Analytics: privacy-aware events, sessions, funnels, cohorts."""

from .analysis import (
    CohortResult,
    CountedItem,
    Dashboard,
    FunnelResult,
    FunnelStep,
    FunnelStepResult,
    TimeBucket,
    dashboard,
    funnel,
    period_start,
    retention_cohorts,
    timeseries,
)
from .errors import AnalyticsError, InvalidEventError, PrivacyError
from .events import PAGEVIEW, Event
from .privacy import PrivacyConfig, anonymize_ip, cookieless_visitor_id, parse_dnt
from .sessions import DEFAULT_SESSION_TIMEOUT, Session, SessionTracker, sessionize
from .store import EventStore, InMemoryStore, SQLiteStore
from .tracker import Analytics
from .utm import UTMParams, parse_utm

__version__ = "0.23.0-alpha"

__all__ = [
    "DEFAULT_SESSION_TIMEOUT",
    "PAGEVIEW",
    "Analytics",
    "AnalyticsError",
    "CohortResult",
    "CountedItem",
    "Dashboard",
    "Event",
    "EventStore",
    "FunnelResult",
    "FunnelStep",
    "FunnelStepResult",
    "InMemoryStore",
    "InvalidEventError",
    "PrivacyConfig",
    "PrivacyError",
    "SQLiteStore",
    "Session",
    "SessionTracker",
    "TimeBucket",
    "UTMParams",
    "__version__",
    "anonymize_ip",
    "cookieless_visitor_id",
    "dashboard",
    "funnel",
    "parse_dnt",
    "parse_utm",
    "period_start",
    "retention_cohorts",
    "sessionize",
    "timeseries",
]
