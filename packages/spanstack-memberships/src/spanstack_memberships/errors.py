"""Errors raised by spanstack-memberships."""

from __future__ import annotations


class MembershipsError(Exception):
    """Base class for all memberships errors."""


class ValidationError(MembershipsError, ValueError):
    """Input failed validation (price, currency, interval, trial, datetime)."""


class NotFoundError(MembershipsError, KeyError):
    """A referenced plan or subscription does not exist."""


class DuplicateError(MembershipsError, ValueError):
    """A plan id, or a live subscription for the same customer+plan, exists."""


class InvalidTransitionError(MembershipsError, ValueError):
    """A subscription state transition is not allowed from the current state."""
