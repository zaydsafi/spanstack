"""Errors raised by spanstack-events."""

from __future__ import annotations


class EventsError(Exception):
    """Base class for all events errors."""


class ValidationError(EventsError, ValueError):
    """Input failed validation (bad datetime/timezone/money/capacity/email)."""


class NotFoundError(EventsError, KeyError):
    """A referenced venue/event/ticket type/order/attendee/code does not exist."""


class InvalidTransitionError(EventsError, ValueError):
    """An event/order/waitlist state transition is not allowed from this state."""


class SoldOutError(EventsError, ValueError):
    """Not enough remaining capacity for the requested ticket quantity."""


class DuplicateCheckInError(InvalidTransitionError):
    """A check-in code was presented after it had already been checked in."""
