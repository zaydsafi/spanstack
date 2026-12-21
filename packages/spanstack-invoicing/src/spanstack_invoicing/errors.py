"""Errors raised by spanstack-invoicing."""

from __future__ import annotations


class InvoicingError(Exception):
    """Base class for all invoicing errors."""


class ValidationError(InvoicingError, ValueError):
    """Input failed validation (bad amount/currency/line/date)."""


class NotFoundError(InvoicingError, KeyError):
    """A referenced customer/invoice/credit note/schedule does not exist."""


class InvalidTransitionError(InvoicingError, ValueError):
    """An invoice/credit-note state transition is not allowed now."""


class OverpaymentError(InvoicingError, ValueError):
    """A payment exceeds the invoice balance and credit is not allowed."""
