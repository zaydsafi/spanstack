"""Spanstack Errors: capture, grouping, issue lifecycle, Sentry ingest subset."""

from .fingerprint import fingerprint_for, normalize_message, normalize_path
from .middleware import ErrorCaptureMiddleware
from .models import (
    Alert,
    Breadcrumb,
    BreadcrumbBuffer,
    ErrorEvent,
    Frame,
    Issue,
    IssueStatus,
)
from .sentry import EnvelopeError, event_from_sentry, ingest_envelope, parse_envelope
from .store import ErrorStore, InMemoryStore, IssueNotFoundError, SQLiteStore
from .tracker import AlertHook, ErrorTracker

__version__ = "0.25.0-alpha"

__all__ = [
    "Alert",
    "AlertHook",
    "Breadcrumb",
    "BreadcrumbBuffer",
    "EnvelopeError",
    "ErrorCaptureMiddleware",
    "ErrorEvent",
    "ErrorStore",
    "ErrorTracker",
    "Frame",
    "InMemoryStore",
    "Issue",
    "IssueNotFoundError",
    "IssueStatus",
    "SQLiteStore",
    "__version__",
    "event_from_sentry",
    "fingerprint_for",
    "ingest_envelope",
    "normalize_message",
    "normalize_path",
    "parse_envelope",
]
