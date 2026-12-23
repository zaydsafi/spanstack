"""Spanstack Privacy: consent, cookie state, export/deletion, retention."""

from .consent import (
    COOKIE_FORMAT_VERSION,
    Clock,
    ConsentCategory,
    ConsentEvent,
    ConsentManager,
    ConsentRecord,
    ConsentState,
    default_categories,
)
from .errors import (
    ExportNotReadyError,
    InvalidConsentError,
    InvalidCookieStateError,
    InvalidRequestStateError,
    InvalidRetentionError,
    PrivacyError,
    UnknownCategoryError,
    UnknownRequestError,
)
from .requests import (
    DeletionRequest,
    DeletionStatus,
    Eraser,
    ExportProvider,
    ExportRequest,
    ExportStatus,
    PrivacyCenter,
    RetentionPolicy,
)

__version__ = "0.25.0-alpha"

__all__ = [
    "COOKIE_FORMAT_VERSION",
    "Clock",
    "ConsentCategory",
    "ConsentEvent",
    "ConsentManager",
    "ConsentRecord",
    "ConsentState",
    "DeletionRequest",
    "DeletionStatus",
    "Eraser",
    "ExportNotReadyError",
    "ExportProvider",
    "ExportRequest",
    "ExportStatus",
    "InvalidConsentError",
    "InvalidCookieStateError",
    "InvalidRequestStateError",
    "InvalidRetentionError",
    "PrivacyCenter",
    "PrivacyError",
    "RetentionPolicy",
    "UnknownCategoryError",
    "UnknownRequestError",
    "__version__",
    "default_categories",
]
