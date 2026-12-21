# Booking (`spanstack-booking`)

Status: **TESTED incl. overlap/buffer/capacity edges (in-memory)** (0.18.0-alpha). Package README is the source; mirrored here.

Booking primitives for Spanstack: resources, availability windows, slot
generation, appointments with conflict detection, a cancellation policy,
reminder hooks and calendar export. All datetimes must be timezone-aware
(naive datetimes raise `NaiveDatetimeError`). No network, no persistence.

```python
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from spanstack_booking import (
    Availability,
    BookingService,
    CancellationPolicy,
    Resource,
    TimeWindow,
    appointment_to_ics,
)

service = BookingService(
    cancellation_policy=CancellationPolicy.free_until_hours(24, late_fee=Decimal("15.00")),
    reminder_offsets=[timedelta(hours=24), timedelta(hours=1)],
)
service.add_resource(
    Resource(id="room-1", name="Room 1", timezone="Asia/Kabul", buffer_after=timedelta(minutes=15)),
    Availability(resource_id="room-1", weekly={0: [TimeWindow(time(9), time(17))]}),  # Mondays
)
service.availability_for("room-1").blackout(date(2026, 12, 28))

slots = service.generate_slots("room-1", date(2026, 12, 21), timedelta(hours=1))
appointment = service.book("room-1", "Amina", slots[0].start, slots[0].end)

service.add_reminder_hook(lambda appt, offset: print("remind", appt.customer, offset))
service.dispatch_reminders(datetime.now(timezone.utc))  # each reminder fires once

result = service.cancel(appointment.id, now=datetime.now(timezone.utc))
result.free, result.fee  # policy outcome; the slot frees immediately

ics = appointment_to_ics(appointment, service.get_resource("room-1"))
```

## Rules worth knowing

- **Availability**: weekly windows are local wall-clock times in the
  resource's IANA timezone. A per-date override replaces the weekly
  windows; `blackout(day)` (or an empty/None override) closes the day.
- **Conflicts** use half-open intervals: touching endpoints do **not**
  conflict (10:00–11:00 and 11:00–12:00 coexist). `buffer_before` /
  `buffer_after` pad each appointment for conflict checks, so with a
  15-minute `buffer_after` an 11:00 start conflicts and 11:15 is the
  first free start. `capacity > 1` allows that many overlaps.
- **Slots** step from each window start by `step` (default: the slot
  duration), must end inside the window, and omit booked/past starts
  unless asked otherwise.
- **Cancellation**: free when cancelled at least `free_until` before
  start (exactly at the boundary is free); later, a flat late fee or a
  percent of the appointment price.
- **Reminders**: hooks are plain callbacks; `dispatch_reminders(now)`
  fires each (appointment, offset) once, only before the start, never
  for cancelled appointments. Scheduling the dispatch loop is yours.
- **Calendar**: `appointment_to_event_dict` for APIs;
  `appointment_to_ics` / `appointment_to_calendar_event` delegate to
  spanstack-calendar for .ics escaping/folding/TZID.

## Honest limits

- In-memory only: no database, no multi-process double-booking guard
  (a lock covers threads in one process).
- Windows are same-day only — no overnight availability, and appointments
  spanning local midnight fail the availability check (opt out with
  `require_within_availability=False`).
- No recurring appointments (spanstack-calendar has recurrence), no
  waitlists, no rescheduling helper (cancel + rebook), no payments —
  the late fee is computed, not charged.
- DST transition days use `zoneinfo` wall-clock construction; nonexistent
  local times (spring-forward gap) are not specially rejected.
