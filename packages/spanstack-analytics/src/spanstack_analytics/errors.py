"""Errors raised by spanstack-analytics."""


class AnalyticsError(Exception):
    """Base class for analytics errors."""


class InvalidEventError(AnalyticsError, ValueError):
    """An event, query or configuration value is invalid."""


class PrivacyError(AnalyticsError, ValueError):
    """A privacy operation (IP anonymization, cookieless id) cannot be done."""
