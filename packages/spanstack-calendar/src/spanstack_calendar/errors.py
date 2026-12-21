"""Errors raised by spanstack-calendar."""

from __future__ import annotations


class CalendarError(Exception):
    """Base class for all calendar errors."""


class InvalidEventError(CalendarError, ValueError):
    """An event (or reminder / interval) failed validation."""


class InvalidRecurrenceError(CalendarError, ValueError):
    """A recurrence rule is invalid or outside the supported RRULE subset."""


class ExpansionLimitError(CalendarError):
    """Recurrence expansion exceeded the occurrence / iteration cap."""


class ICalendarError(CalendarError, ValueError):
    """iCalendar (.ics) text could not be parsed."""
