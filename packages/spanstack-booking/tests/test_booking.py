# spanstack-booking: resources, availability, slots, conflicts, policy, reminders.
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from spanstack_booking import (
    Appointment,
    AppointmentStatus,
    Availability,
    BookingConflictError,
    BookingService,
    CancellationPolicy,
    InvalidAppointmentError,
    InvalidAvailabilityError,
    InvalidResourceError,
    NaiveDatetimeError,
    OutsideAvailabilityError,
    Resource,
    TimeWindow,
    appointment_to_event_dict,
    appointment_to_ics,
)

MONDAY = date(2026, 12, 21)  # a Monday
TUESDAY = date(2026, 12, 22)


def at(day, hour, minute=0, tz=UTC):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz)


def service_with_room(**resource_kwargs):
    service = BookingService()
    room = Resource(id="room-1", name="Room 1", **resource_kwargs)
    availability = Availability(
        resource_id="room-1",
        weekly={0: [TimeWindow(time(9), time(17))], 1: [TimeWindow(time(9), time(17))]},
    )
    service.add_resource(room, availability)
    return service


# -- resources / windows --------------------------------------------------------


def test_resource_validation():
    with pytest.raises(InvalidResourceError):
        Resource(name=" ")
    with pytest.raises(InvalidResourceError):
        Resource(name="R", capacity=0)
    with pytest.raises(InvalidResourceError):
        Resource(name="R", timezone="Not/AZone")
    with pytest.raises(InvalidResourceError):
        Resource(name="R", buffer_after=timedelta(minutes=-5))
    assert Resource(name="R", timezone="Asia/Kabul").tz == ZoneInfo("Asia/Kabul")


def test_time_window_parse_and_validation():
    window = TimeWindow.parse("09:30-12:00")
    assert window.start == time(9, 30) and window.duration == timedelta(hours=2, minutes=30)
    with pytest.raises(InvalidAvailabilityError):
        TimeWindow(time(17), time(9))  # overnight not supported
    with pytest.raises(InvalidAvailabilityError):
        TimeWindow.parse("nine to five")


def test_availability_overlapping_windows_rejected():
    with pytest.raises(InvalidAvailabilityError):
        Availability(resource_id="r", weekly={0: ["09:00-12:00", "11:00-13:00"]})
    with pytest.raises(InvalidAvailabilityError):
        Availability(resource_id="r", weekly={7: ["09:00-12:00"]})
    # Touching windows are fine.
    Availability(resource_id="r", weekly={0: ["09:00-12:00", "12:00-17:00"]})


def test_availability_override_and_blackout():
    availability = Availability(resource_id="r", weekly={0: ["09:00-17:00"], 1: ["09:00-17:00"]})
    availability.set_override(MONDAY, ["10:00-12:00"])
    availability.blackout(TUESDAY)
    assert availability.windows_for(MONDAY) == (TimeWindow(time(10), time(12)),)
    assert availability.windows_for(TUESDAY) == ()
    assert availability.is_blackout(TUESDAY)
    availability.clear_override(TUESDAY)
    assert availability.windows_for(TUESDAY) == (TimeWindow(time(9), time(17)),)


# -- slot generation --------------------------------------------------------------


def test_generate_slots_basic_and_step():
    service = service_with_room()
    slots = service.generate_slots("room-1", MONDAY, timedelta(hours=1))
    assert [s.start.hour for s in slots] == list(range(9, 17))
    assert all(s.end - s.start == timedelta(hours=1) for s in slots)
    stepped = service.generate_slots(
        "room-1", MONDAY, timedelta(hours=1), step=timedelta(minutes=30)
    )
    assert len(stepped) == 15  # last start 16:00
    assert stepped[1].start == at(MONDAY, 9, 30)


def test_generate_slots_weekend_and_blackout_empty():
    service = service_with_room()
    saturday = date(2026, 12, 26)
    assert service.generate_slots("room-1", saturday, timedelta(hours=1)) == []
    service.availability_for("room-1").blackout(MONDAY)
    assert service.generate_slots("room-1", MONDAY, timedelta(hours=1)) == []


def test_generate_slots_exclude_booked_and_past():
    service = service_with_room()
    service.book("room-1", "Amina", at(MONDAY, 10), at(MONDAY, 11))
    slots = service.generate_slots("room-1", MONDAY, timedelta(hours=1))
    assert at(MONDAY, 10) not in [s.start for s in slots]
    assert len(slots) == 7
    with_booked = service.generate_slots("room-1", MONDAY, timedelta(hours=1), include_booked=True)
    assert len(with_booked) == 8
    future_only = service.generate_slots(
        "room-1", MONDAY, timedelta(hours=1), now=at(MONDAY, 13, 30)
    )
    assert [s.start.hour for s in future_only] == [14, 15, 16]


def test_generate_slots_range_and_timezone():
    service = BookingService()
    room = Resource(id="kabul", name="Kabul office", timezone="Asia/Kabul")
    service.add_resource(
        room, Availability(resource_id="kabul", weekly={0: ["09:00-11:00"], 1: ["09:00-11:00"]})
    )
    slots = service.generate_slots_range("kabul", MONDAY, TUESDAY, timedelta(hours=1))
    assert len(slots) == 4
    assert slots[0].start.utcoffset() == timedelta(hours=4, minutes=30)
    assert slots[0].start.astimezone(UTC) == at(MONDAY, 4, 30)


def test_slot_must_fit_inside_window():
    service = service_with_room()
    # 3h slots in a 9-17 window stepping 3h: 9, 12, 15 (15+3=18 overflows)
    slots = service.generate_slots("room-1", MONDAY, timedelta(hours=3))
    assert [s.start.hour for s in slots] == [9, 12]


# -- booking / conflicts -------------------------------------------------------------


def test_book_and_overlap_conflict():
    service = service_with_room()
    appointment = service.book("room-1", "Amina", at(MONDAY, 10), at(MONDAY, 11))
    assert appointment.status is AppointmentStatus.BOOKED
    with pytest.raises(BookingConflictError):
        service.book("room-1", "Bilal", at(MONDAY, 10, 30), at(MONDAY, 11, 30))
    with pytest.raises(BookingConflictError):
        service.book("room-1", "Bilal", at(MONDAY, 9), at(MONDAY, 12))  # engulfs
    assert not service.is_available("room-1", at(MONDAY, 10, 15), at(MONDAY, 10, 45))


def test_touching_endpoints_do_not_conflict():
    service = service_with_room()
    service.book("room-1", "Amina", at(MONDAY, 10), at(MONDAY, 11))
    service.book("room-1", "Bilal", at(MONDAY, 11), at(MONDAY, 12))  # starts at end
    service.book("room-1", "Cem", at(MONDAY, 9), at(MONDAY, 10))  # ends at start
    assert len(service.appointments("room-1")) == 3


def test_buffer_after_blocks_immediate_next():
    service = service_with_room(buffer_after=timedelta(minutes=15))
    service.book("room-1", "Amina", at(MONDAY, 10), at(MONDAY, 11))
    with pytest.raises(BookingConflictError):
        service.book("room-1", "Bilal", at(MONDAY, 11), at(MONDAY, 12))
    # Exactly at buffer end is fine (touching the blocked interval).
    service.book("room-1", "Bilal", at(MONDAY, 11, 15), at(MONDAY, 12))


def test_buffer_before_blocks_immediate_previous():
    service = service_with_room(buffer_before=timedelta(minutes=15))
    service.book("room-1", "Amina", at(MONDAY, 11), at(MONDAY, 12))
    with pytest.raises(BookingConflictError):
        service.book("room-1", "Bilal", at(MONDAY, 10), at(MONDAY, 11))
    service.book("room-1", "Bilal", at(MONDAY, 9, 45), at(MONDAY, 10, 45))


def test_capacity_allows_overlaps_up_to_limit():
    service = service_with_room(capacity=2)
    service.book("room-1", "A", at(MONDAY, 10), at(MONDAY, 11))
    service.book("room-1", "B", at(MONDAY, 10), at(MONDAY, 11))
    with pytest.raises(BookingConflictError):
        service.book("room-1", "C", at(MONDAY, 10), at(MONDAY, 11))
    service.book("room-1", "C", at(MONDAY, 11), at(MONDAY, 12))  # touching: fine


def test_outside_availability_rejected():
    service = service_with_room()
    with pytest.raises(OutsideAvailabilityError):
        service.book("room-1", "A", at(MONDAY, 8), at(MONDAY, 9))
    with pytest.raises(OutsideAvailabilityError):
        service.book("room-1", "A", at(MONDAY, 16, 30), at(MONDAY, 17, 30))
    # Opting out of the availability check allows it (conflicts still checked).
    service.book("room-1", "A", at(MONDAY, 18), at(MONDAY, 19), require_within_availability=False)


def test_booking_in_other_timezone_inside_window():
    service = BookingService()
    room = Resource(id="kabul", name="Kabul office", timezone="Asia/Kabul")
    service.add_resource(room, Availability(resource_id="kabul", weekly={0: ["09:00-17:00"]}))
    # 09:00 Kabul == 04:30 UTC.
    appointment = service.book("kabul", "Amina", at(MONDAY, 4, 30), at(MONDAY, 5, 30))
    assert appointment.start == at(MONDAY, 4, 30)
    with pytest.raises(OutsideAvailabilityError):
        service.book("kabul", "Bilal", at(MONDAY, 3, 0), at(MONDAY, 4, 0))


def test_naive_datetimes_rejected():
    service = service_with_room()
    naive = datetime(2026, 12, 21, 10, 0)
    with pytest.raises(NaiveDatetimeError):
        service.book("room-1", "A", naive, at(MONDAY, 11))
    with pytest.raises(NaiveDatetimeError):
        service.generate_slots("room-1", MONDAY, timedelta(hours=1), now=naive)
    appointment = service.book("room-1", "A", at(MONDAY, 10), at(MONDAY, 11))
    with pytest.raises(NaiveDatetimeError):
        service.cancel(appointment.id, now=naive)


def test_appointment_validation():
    with pytest.raises(InvalidAppointmentError):
        Appointment(resource_id="r", customer="A", start=at(MONDAY, 11), end=at(MONDAY, 11))
    with pytest.raises(InvalidAppointmentError):
        Appointment(
            resource_id="r", customer="A", start=at(MONDAY, 10), end=at(MONDAY, 11), price=9.99
        )


def test_unknown_resource_and_duplicate():
    service = service_with_room()
    with pytest.raises(InvalidResourceError):
        service.book("nope", "A", at(MONDAY, 10), at(MONDAY, 11))
    with pytest.raises(InvalidResourceError):
        service.add_resource(Resource(id="room-1", name="Again"))


# -- cancellation policy ----------------------------------------------------------------


def test_cancel_free_until_boundary():
    policy = CancellationPolicy.free_until_hours(24, late_fee=Decimal("15.00"))
    service = BookingService(cancellation_policy=policy)
    room = Resource(id="r", name="R")
    service.add_resource(room)
    appointment = service.book("r", "A", at(TUESDAY, 10), at(TUESDAY, 11))
    # Exactly 24h before: still free.
    result = service.cancel(appointment.id, now=at(MONDAY, 10))
    assert result.free and result.fee == Decimal(0)
    assert appointment.status is AppointmentStatus.CANCELLED
    assert appointment.cancelled_at == at(MONDAY, 10)


def test_cancel_late_fee_flat_and_slot_freed():
    policy = CancellationPolicy.free_until_hours(24, late_fee=Decimal("15.00"))
    service = BookingService(cancellation_policy=policy)
    service.add_resource(Resource(id="r", name="R"))
    appointment = service.book("r", "A", at(TUESDAY, 10), at(TUESDAY, 11))
    result = service.cancel(appointment.id, now=at(MONDAY, 10, 1))  # 23h59m before
    assert not result.free and result.fee == Decimal("15.00")
    # Cancelled slot can be rebooked.
    service.book("r", "B", at(TUESDAY, 10), at(TUESDAY, 11))
    with pytest.raises(InvalidAppointmentError):
        service.cancel(appointment.id, now=at(MONDAY, 11))  # already cancelled


def test_cancel_late_fee_percent_of_price():
    policy = CancellationPolicy.free_until_hours(48, late_fee_percent=Decimal(50))
    service = BookingService(cancellation_policy=policy)
    service.add_resource(Resource(id="r", name="R"))
    appointment = service.book("r", "A", at(TUESDAY, 10), at(TUESDAY, 11), price=Decimal("80.00"))
    result = service.cancel(appointment.id, now=at(MONDAY, 10))
    assert result.fee == Decimal("40.00") and result.currency == "USD"


def test_complete_and_no_show():
    service = service_with_room()
    a = service.book("room-1", "A", at(MONDAY, 10), at(MONDAY, 11))
    b = service.book("room-1", "B", at(MONDAY, 11), at(MONDAY, 12))
    service.complete(a.id)
    service.mark_no_show(b.id)
    assert a.status is AppointmentStatus.COMPLETED
    assert b.status is AppointmentStatus.NO_SHOW
    assert service.appointments(status=AppointmentStatus.BOOKED) == []
    with pytest.raises(InvalidAppointmentError):
        service.complete(a.id)


# -- reminders ----------------------------------------------------------------------------


def test_reminders_due_and_dispatch_once():
    service = BookingService(reminder_offsets=[timedelta(hours=24), timedelta(hours=1)])
    service.add_resource(Resource(id="r", name="R"))
    appointment = service.book("r", "Amina", at(TUESDAY, 10), at(TUESDAY, 11))
    calls = []
    service.add_reminder_hook(lambda appt, offset: calls.append((appt.id, offset)))

    assert service.due_reminders(at(date(2026, 12, 20), 9)) == []
    due = service.dispatch_reminders(at(MONDAY, 10))  # exactly 24h before
    assert [d.offset for d in due] == [timedelta(hours=24)]
    assert calls == [(appointment.id, timedelta(hours=24))]
    # Not dispatched twice; 1h reminder not yet due.
    assert service.dispatch_reminders(at(MONDAY, 12)) == []
    due = service.dispatch_reminders(at(TUESDAY, 9, 30))
    assert [d.offset for d in due] == [timedelta(hours=1)]
    # Nothing after start.
    assert service.dispatch_reminders(at(TUESDAY, 10, 30)) == []
    assert len(calls) == 2


def test_no_reminders_for_cancelled():
    service = BookingService(reminder_offsets=[timedelta(hours=1)])
    service.add_resource(Resource(id="r", name="R"))
    appointment = service.book("r", "A", at(MONDAY, 12), at(MONDAY, 13))
    service.cancel(appointment.id, now=at(MONDAY, 9))
    assert service.due_reminders(at(MONDAY, 11, 30)) == []


# -- calendar export -------------------------------------------------------------------------


def test_event_dict_and_ics_export():
    service = service_with_room()
    appointment = service.book(
        "room-1", "Amina", at(MONDAY, 10), at(MONDAY, 11), title="Checkup, first"
    )
    room = service.get_resource("room-1")
    as_dict = appointment_to_event_dict(appointment, room)
    assert as_dict["title"] == "Checkup, first"
    assert as_dict["start"] == "2026-12-21T10:00:00+00:00"
    assert as_dict["location"] == "Room 1"

    ics = appointment_to_ics(
        appointment, room, reminder_offsets=(timedelta(minutes=30),), dtstamp=at(MONDAY, 8)
    )
    assert "BEGIN:VCALENDAR" in ics and "BEGIN:VEVENT" in ics
    assert "DTSTART:20261221T100000Z" in ics
    assert "DTEND:20261221T110000Z" in ics
    assert "SUMMARY:Checkup\\, first" in ics  # comma escaped by spanstack-calendar
    assert "TRIGGER:-PT30M" in ics
    assert ics.endswith("\r\n")
