"""Errors raised by spanstack-listings."""

from __future__ import annotations


class ListingsError(Exception):
    """Base class for all listings errors."""


class ValidationError(ListingsError, ValueError):
    """Input failed validation (price/currency/coordinates/filters/...)."""


class NotFoundError(ListingsError, KeyError):
    """A referenced listing or inquiry does not exist."""


class InvalidTransitionError(ListingsError, ValueError):
    """A listing status transition is not allowed from the current status."""
