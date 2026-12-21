"""Errors raised by spanstack-crm."""

from __future__ import annotations


class CrmError(Exception):
    """Base class for all CRM errors."""


class ValidationError(CrmError, ValueError):
    """Input failed validation (bad email/phone/value/stage configuration)."""


class NotFoundError(CrmError, KeyError):
    """A referenced contact/company/deal/activity/note does not exist."""


class DuplicateError(CrmError, ValueError):
    """A contact with the same normalized email or phone already exists."""


class InvalidTransitionError(CrmError, ValueError):
    """A deal/activity state transition is not allowed from the current state."""
