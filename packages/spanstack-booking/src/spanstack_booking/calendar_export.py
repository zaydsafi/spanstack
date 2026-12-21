"""Calendar integration hook: export an appointment as dict or .ics.

The .ics path delegates to ``spanstack_calendar`` (``Event`` + ``to_ics``)
so escaping, folding and TZID handling match the calendar package.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from spanstack_calendar import Event, Reminder, to_ics

from .appointments import Appointment
from .resources import Resource


def _summary(appointment: Appointment, resource: Resource | None) -> str:
    if appointment.title:
        return appointment.title
    where = f" at {resource.name}" if resource is not None else ""
    return f"Appointment for {appointment.customer}{where}"


def appointment_to_event_dict(
    appointment: Appointment, resource: Resource | None = None
) -> dict[str, Any]:
    """Plain-dict event (JSON-friendly) for calendar systems / APIs."""
    return {
        "uid": f"{appointment.id}@spanstack-booking",
        "title": _summary(appointment, resource),
        "start": appointment.start.isoformat(),
        "end": appointment.end.isoformat(),
        "location": resource.name if resource is not None else "",
        "description": appointment.notes,
        "status": appointment.status.value,
        "resource_id": appointment.resource_id,
        "customer": appointment.customer,
    }


def appointment_to_calendar_event(
    appointment: Appointment,
    resource: Resource | None = None,
    *,
    reminder_offsets: tuple[timedelta, ...] = (),
) -> Event:
    """A ``spanstack_calendar.Event`` for this appointment."""
    return Event(
        title=_summary(appointment, resource),
        start=appointment.start,
        end=appointment.end,
        location=resource.name if resource is not None else "",
        description=appointment.notes,
        uid=f"{appointment.id}@spanstack-booking",
        reminders=tuple(Reminder(offset=offset) for offset in reminder_offsets),
    )


def appointment_to_ics(
    appointment: Appointment,
    resource: Resource | None = None,
    *,
    reminder_offsets: tuple[timedelta, ...] = (),
    dtstamp: datetime | None = None,
) -> str:
    """iCalendar (.ics) text with one VEVENT for this appointment."""
    event = appointment_to_calendar_event(appointment, resource, reminder_offsets=reminder_offsets)
    return to_ics([event], prodid="-//Spanstack//spanstack-booking//EN", dtstamp=dtstamp)
