"""Errors raised by spanstack-booking."""

from __future__ import annotations


class BookingError(Exception):
    """Base class for all booking errors."""


class InvalidResourceError(BookingError, ValueError):
    """A resource failed validation, or an unknown/duplicate resource id."""


class InvalidAvailabilityError(BookingError, ValueError):
    """An availability window / schedule / override failed validation."""


class NaiveDatetimeError(BookingError, ValueError):
    """A naive datetime was passed where timezone-aware is required."""


class InvalidAppointmentError(BookingError, ValueError):
    """An appointment failed validation (bad range, unknown id, wrong state)."""


class BookingConflictError(BookingError):
    """The requested time overlaps existing bookings beyond resource capacity."""


class OutsideAvailabilityError(BookingError, ValueError):
    """The requested time is not inside the resource's availability windows."""
