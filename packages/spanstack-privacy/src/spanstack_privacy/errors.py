"""Errors raised by spanstack-privacy."""

from __future__ import annotations


class PrivacyError(Exception):
    """Base class for all privacy errors."""


class InvalidConsentError(PrivacyError, ValueError):
    """A consent operation is invalid (e.g. disabling a necessary category)."""


class UnknownCategoryError(PrivacyError, KeyError):
    """A consent/retention category is not registered."""


class InvalidCookieStateError(PrivacyError, ValueError):
    """A serialized cookie-consent value could not be parsed or validated."""


class UnknownRequestError(PrivacyError, KeyError):
    """An export/deletion request id is not present."""


class InvalidRequestStateError(PrivacyError, ValueError):
    """A workflow transition is not allowed from the request's status."""


class ExportNotReadyError(InvalidRequestStateError):
    """Export data was requested before it is ready (or after it expired)."""


class InvalidRetentionError(PrivacyError, ValueError):
    """A retention policy or record failed validation."""
