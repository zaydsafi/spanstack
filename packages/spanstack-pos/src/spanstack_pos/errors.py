"""Errors raised by spanstack-pos."""

from __future__ import annotations


class PosError(Exception):
    """Base class for all POS errors."""


class ValidationError(PosError, ValueError):
    """Input failed validation (bad money/currency/quantity/discount)."""


class NotFoundError(PosError, KeyError):
    """A referenced register/shift/product/sale/refund does not exist."""


class DuplicateError(PosError, ValueError):
    """A product SKU or register name already exists."""


class InvalidTransitionError(PosError, ValueError):
    """A shift/sale state transition is not allowed from the current state."""


class InsufficientPaymentError(PosError, ValueError):
    """Payments do not cover the sale total (or non-cash overpays)."""
