"""Errors raised by spanstack-donations."""

from __future__ import annotations


class DonationsError(Exception):
    """Base class for all donations errors."""


class ValidationError(DonationsError, ValueError):
    """Input failed validation (bad datetime/money/currency/fee/email)."""


class NotFoundError(DonationsError, KeyError):
    """A referenced campaign/donation/pledge/receipt does not exist."""


class InvalidTransitionError(DonationsError, ValueError):
    """A campaign/pledge/donation state transition is not allowed from this state."""
