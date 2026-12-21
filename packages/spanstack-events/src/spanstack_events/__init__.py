"""Spanstack events: venues, events, tickets, orders, waitlist, check-in."""

from .errors import (
    DuplicateCheckInError,
    EventsError,
    InvalidTransitionError,
    NotFoundError,
    SoldOutError,
    ValidationError,
)
from .events import (
    DEFAULT_HOLD,
    Attendee,
    Event,
    EventManager,
    Events,
    EventStatus,
    Order,
    OrderItem,
    OrderStatus,
    RevenueSummary,
    TicketType,
    Venue,
    WaitlistEntry,
    WaitlistStatus,
    validate_timezone_name,
)

__version__ = "0.24.0-alpha"

__all__ = [
    "DEFAULT_HOLD",
    "Attendee",
    "DuplicateCheckInError",
    "Event",
    "EventManager",
    "EventStatus",
    "Events",
    "EventsError",
    "InvalidTransitionError",
    "NotFoundError",
    "Order",
    "OrderItem",
    "OrderStatus",
    "RevenueSummary",
    "SoldOutError",
    "TicketType",
    "ValidationError",
    "Venue",
    "WaitlistEntry",
    "WaitlistStatus",
    "__version__",
    "validate_timezone_name",
]
