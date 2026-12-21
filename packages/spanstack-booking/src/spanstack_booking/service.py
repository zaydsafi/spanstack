"""BookingService: slot generation, conflict-checked booking, reminders.

Conflict rule (half-open intervals): an existing appointment blocks
``[start - buffer_before, end + buffer_after)``; a new appointment is
checked with its own buffers applied the same way. Touching endpoints do
not conflict — a 10:00-11:00 booking and an 11:00-12:00 booking coexist
when buffers are zero; with a 15-minute ``buffer_after`` the 11:00 start
conflicts because the first booking blocks until 11:15.

A resource with ``capacity > 1`` accepts that many overlapping
appointments; the next overlapping one conflicts.

In-memory only; persistence is the caller's job.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from ._util import overlaps, require_aware
from .appointments import (
    Appointment,
    AppointmentStatus,
    CancellationPolicy,
    CancellationResult,
)
from .availability import Availability
from .errors import (
    BookingConflictError,
    InvalidAppointmentError,
    InvalidResourceError,
    OutsideAvailabilityError,
)
from .resources import Resource

ReminderHook = Callable[[Appointment, timedelta], None]


@dataclass(frozen=True)
class Slot:
    """One bookable start/end pair generated from availability."""

    resource_id: str
    start: datetime
    end: datetime

    @property
    def duration(self) -> timedelta:
        return self.end - self.start


@dataclass(frozen=True)
class DueReminder:
    appointment: Appointment
    offset: timedelta  # how long before start this reminder fires
    fire_at: datetime


class BookingService:
    """Registry of resources + availability + appointments."""

    def __init__(
        self,
        *,
        cancellation_policy: CancellationPolicy | None = None,
        reminder_offsets: Iterable[timedelta] = (timedelta(hours=24), timedelta(hours=1)),
    ) -> None:
        self._lock = threading.Lock()
        self._resources: dict[str, Resource] = {}
        self._availability: dict[str, Availability] = {}
        self._appointments: dict[str, Appointment] = {}
        self.cancellation_policy = cancellation_policy or CancellationPolicy()
        self.reminder_offsets = tuple(reminder_offsets)
        for offset in self.reminder_offsets:
            if not isinstance(offset, timedelta) or offset < timedelta(0):
                raise InvalidAppointmentError("reminder offsets must be non-negative timedeltas")
        self._reminder_hooks: list[ReminderHook] = []
        self._dispatched: set[tuple[str, timedelta]] = set()

    # -- registry ------------------------------------------------------------
    def add_resource(
        self, resource: Resource, availability: Availability | None = None
    ) -> Resource:
        with self._lock:
            if resource.id in self._resources:
                raise InvalidResourceError(f"duplicate resource id: {resource.id!r}")
            if availability is not None and availability.resource_id != resource.id:
                raise InvalidResourceError(
                    f"availability is for {availability.resource_id!r}, not {resource.id!r}"
                )
            self._resources[resource.id] = resource
            if availability is not None:
                self._availability[resource.id] = availability
            return resource

    def set_availability(self, availability: Availability) -> None:
        with self._lock:
            if availability.resource_id not in self._resources:
                raise InvalidResourceError(f"unknown resource: {availability.resource_id!r}")
            self._availability[availability.resource_id] = availability

    def get_resource(self, resource_id: str) -> Resource:
        try:
            return self._resources[resource_id]
        except KeyError:
            raise InvalidResourceError(f"unknown resource: {resource_id!r}") from None

    def resources(self, *, active_only: bool = False) -> list[Resource]:
        out = list(self._resources.values())
        return [r for r in out if r.active] if active_only else out

    def availability_for(self, resource_id: str) -> Availability | None:
        self.get_resource(resource_id)
        return self._availability.get(resource_id)

    # -- conflict detection ----------------------------------------------------
    def _blocked(self, resource: Resource, appointment: Appointment) -> tuple[datetime, datetime]:
        return (
            appointment.start - resource.buffer_before,
            appointment.end + resource.buffer_after,
        )

    def conflicts(
        self,
        resource_id: str,
        start: datetime,
        end: datetime,
        *,
        exclude_appointment_id: str | None = None,
    ) -> list[Appointment]:
        """Active appointments whose buffered interval overlaps the request."""
        resource = self.get_resource(resource_id)
        require_aware(start, "start")
        require_aware(end, "end")
        if end <= start:
            raise InvalidAppointmentError(f"end ({end}) must be after start ({start})")
        wanted = (start - resource.buffer_before, end + resource.buffer_after)
        out = []
        for appointment in self._appointments.values():
            if (
                appointment.resource_id != resource_id
                or not appointment.is_active
                or appointment.id == exclude_appointment_id
            ):
                continue
            blocked_start, blocked_end = self._blocked(resource, appointment)
            if overlaps(wanted[0], wanted[1], blocked_start, blocked_end):
                out.append(appointment)
        return sorted(out, key=lambda a: a.start)

    def is_available(self, resource_id: str, start: datetime, end: datetime) -> bool:
        resource = self.get_resource(resource_id)
        return len(self.conflicts(resource_id, start, end)) < resource.capacity

    # -- slots -------------------------------------------------------------------
    def generate_slots(
        self,
        resource_id: str,
        day: date,
        duration: timedelta,
        *,
        step: timedelta | None = None,
        now: datetime | None = None,
        include_booked: bool = False,
    ) -> list[Slot]:
        """Slots of ``duration`` inside ``day``'s windows (resource timezone).

        Starts step by ``step`` (default: ``duration``) from each window's
        start; a slot must end by the window end. Slots conflicting with
        existing bookings (buffers/capacity included) are omitted unless
        ``include_booked``; slots starting before ``now`` are omitted when
        ``now`` is given. A resource without availability yields no slots.
        """
        resource = self.get_resource(resource_id)
        if not isinstance(duration, timedelta) or duration <= timedelta(0):
            raise InvalidAppointmentError("slot duration must be a positive timedelta")
        step = step or duration
        if step <= timedelta(0):
            raise InvalidAppointmentError("slot step must be a positive timedelta")
        if now is not None:
            require_aware(now, "now")
        availability = self._availability.get(resource_id)
        if availability is None or not resource.active:
            return []
        slots: list[Slot] = []
        for window_start, window_end in availability.intervals_for(day, resource):
            start = window_start
            while start + duration <= window_end:
                end = start + duration
                if (now is None or start >= now) and (
                    include_booked or self.is_available(resource_id, start, end)
                ):
                    slots.append(Slot(resource_id=resource_id, start=start, end=end))
                start += step
        return slots

    def generate_slots_range(
        self,
        resource_id: str,
        first_day: date,
        last_day: date,
        duration: timedelta,
        **kwargs: object,
    ) -> list[Slot]:
        """Slots for every day from ``first_day`` to ``last_day`` inclusive."""
        if last_day < first_day:
            raise InvalidAppointmentError("last_day must not be before first_day")
        slots: list[Slot] = []
        day = first_day
        while day <= last_day:
            slots.extend(self.generate_slots(resource_id, day, duration, **kwargs))  # type: ignore[arg-type]
            day += timedelta(days=1)
        return slots

    # -- booking -------------------------------------------------------------------
    def book(
        self,
        resource_id: str,
        customer: str,
        start: datetime,
        end: datetime,
        *,
        title: str = "",
        notes: str = "",
        price: Decimal | int | str | None = None,
        currency: str = "USD",
        require_within_availability: bool = True,
    ) -> Appointment:
        """Book ``[start, end)``; raises on conflict or outside availability.

        Availability is enforced only when the resource has an
        :class:`Availability` registered and
        ``require_within_availability`` is true.
        """
        resource = self.get_resource(resource_id)
        if not resource.active:
            raise InvalidResourceError(f"resource {resource_id!r} is not active")
        appointment = Appointment(
            resource_id=resource_id,
            customer=customer,
            start=start,
            end=end,
            title=title,
            notes=notes,
            price=price,  # type: ignore[arg-type]
            currency=currency,
        )
        with self._lock:
            availability = self._availability.get(resource_id)
            if (
                require_within_availability
                and availability is not None
                and not availability.contains(resource, start, end)
            ):
                raise OutsideAvailabilityError(
                    f"{start}..{end} is outside availability of {resource.name!r}"
                )
            clashing = self.conflicts(resource_id, start, end)
            if len(clashing) >= resource.capacity:
                raise BookingConflictError(
                    f"{resource.name!r} is already booked at {start}..{end} "
                    f"(capacity {resource.capacity}, {len(clashing)} overlapping)"
                )
            self._appointments[appointment.id] = appointment
            return appointment

    def get_appointment(self, appointment_id: str) -> Appointment:
        try:
            return self._appointments[appointment_id]
        except KeyError:
            raise InvalidAppointmentError(f"unknown appointment: {appointment_id!r}") from None

    def appointments(
        self,
        resource_id: str | None = None,
        *,
        status: AppointmentStatus | None = None,
    ) -> list[Appointment]:
        out = [
            a
            for a in self._appointments.values()
            if (resource_id is None or a.resource_id == resource_id)
            and (status is None or a.status is status)
        ]
        return sorted(out, key=lambda a: a.start)

    def cancel(
        self,
        appointment_id: str,
        *,
        now: datetime,
        policy: CancellationPolicy | None = None,
    ) -> CancellationResult:
        """Cancel a booked appointment; the slot frees up immediately."""
        require_aware(now, "now")
        with self._lock:
            appointment = self.get_appointment(appointment_id)
            if appointment.status is not AppointmentStatus.BOOKED:
                raise InvalidAppointmentError(
                    f"appointment {appointment_id!r} is {appointment.status.value}, cannot cancel"
                )
            result = (policy or self.cancellation_policy).evaluate(appointment, now)
            appointment.status = AppointmentStatus.CANCELLED
            appointment.cancelled_at = now
            return result

    def complete(self, appointment_id: str) -> Appointment:
        return self._set_status(appointment_id, AppointmentStatus.COMPLETED)

    def mark_no_show(self, appointment_id: str) -> Appointment:
        return self._set_status(appointment_id, AppointmentStatus.NO_SHOW)

    def _set_status(self, appointment_id: str, status: AppointmentStatus) -> Appointment:
        with self._lock:
            appointment = self.get_appointment(appointment_id)
            if appointment.status is not AppointmentStatus.BOOKED:
                raise InvalidAppointmentError(
                    f"appointment {appointment_id!r} is {appointment.status.value}"
                )
            appointment.status = status
            return appointment

    # -- reminders -------------------------------------------------------------------
    def add_reminder_hook(self, hook: ReminderHook) -> ReminderHook:
        """Register ``hook(appointment, offset)`` called by dispatch_reminders."""
        self._reminder_hooks.append(hook)
        return hook

    def due_reminders(self, now: datetime) -> list[DueReminder]:
        """Reminders whose fire time has arrived and not yet dispatched.

        A reminder fires at ``start - offset``; it is due when
        ``fire_at <= now < start`` (no reminders after the appointment
        starts, none for cancelled appointments).
        """
        require_aware(now, "now")
        due: list[DueReminder] = []
        for appointment in self.appointments(status=AppointmentStatus.BOOKED):
            for offset in self.reminder_offsets:
                fire_at = appointment.start - offset
                if (
                    fire_at <= now < appointment.start
                    and (appointment.id, offset) not in self._dispatched
                ):
                    due.append(DueReminder(appointment=appointment, offset=offset, fire_at=fire_at))
        return sorted(due, key=lambda d: d.fire_at)

    def dispatch_reminders(self, now: datetime) -> list[DueReminder]:
        """Call every reminder hook for each due reminder, exactly once each."""
        due = self.due_reminders(now)
        for reminder in due:
            for hook in self._reminder_hooks:
                hook(reminder.appointment, reminder.offset)
            self._dispatched.add((reminder.appointment.id, reminder.offset))
        return due
