"""Spanstack Booking: resources, availability, slots, appointments."""

from .appointments import (
    Appointment,
    AppointmentStatus,
    CancellationPolicy,
    CancellationResult,
)
from .availability import Availability, TimeWindow
from .calendar_export import (
    appointment_to_calendar_event,
    appointment_to_event_dict,
    appointment_to_ics,
)
from .errors import (
    BookingConflictError,
    BookingError,
    InvalidAppointmentError,
    InvalidAvailabilityError,
    InvalidResourceError,
    NaiveDatetimeError,
    OutsideAvailabilityError,
)
from .resources import Resource
from .service import BookingService, DueReminder, ReminderHook, Slot

__version__ = "0.24.0-alpha"

__all__ = [
    "Appointment",
    "AppointmentStatus",
    "Availability",
    "BookingConflictError",
    "BookingError",
    "BookingService",
    "CancellationPolicy",
    "CancellationResult",
    "DueReminder",
    "InvalidAppointmentError",
    "InvalidAvailabilityError",
    "InvalidResourceError",
    "NaiveDatetimeError",
    "OutsideAvailabilityError",
    "ReminderHook",
    "Resource",
    "Slot",
    "TimeWindow",
    "__version__",
    "appointment_to_calendar_event",
    "appointment_to_event_dict",
    "appointment_to_ics",
]
