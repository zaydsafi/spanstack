"""Errors raised by spanstack-hr."""

from __future__ import annotations


class HrError(Exception):
    """Base class for all HR errors."""


class ValidationError(HrError, ValueError):
    """Input failed validation (bad name/date/days/manager cycle/overlap)."""


class NotFoundError(HrError, KeyError):
    """A referenced department/employee/leave type/request does not exist."""


class DuplicateError(HrError, ValueError):
    """A department name, employee email or required document already exists."""


class InvalidTransitionError(HrError, ValueError):
    """A leave/attendance/employment state transition is not allowed."""


class InsufficientBalanceError(HrError, ValueError):
    """Approving the leave request would exceed the employee's balance."""
