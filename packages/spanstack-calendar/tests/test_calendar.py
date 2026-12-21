# spanstack-calendar: events, RRULE subset, .ics, free/busy, reminders.
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from spanstack_calendar import (
    Event,
    ExpansionLimitError,
    Frequency,
    ICalendarError,
    InvalidEventError,
    InvalidRecurrenceError,
    RecurrenceRule,
    Reminder,
    TimeInterval,
    busy_intervals,
    due_reminders,
    expand,
    find_free_slots,
    fold_line,
    is_free,
    merge_intervals,
    parse_ics,
    to_ics,
)

NY = ZoneInfo("America/New_York")
KABUL = ZoneInfo("Asia/Kabul")
YEAR_2026 = (datetime(2026, 1, 1, tzinfo=UTC), datetime(2027, 1, 1, tzinfo=UTC))


def make(title="Meet", start=None, rule=None, **kwargs):
    start = start or datetime(2026, 1, 5, 9, 0, tzinfo=UTC)  # a Monday
    return Event(
        title=title,
        start=start,
        end=start + timedelta(hours=1),
        recurrence=RecurrenceRule.parse(rule) if rule else None,
        **kwargs,
    )


def starts(event, window=YEAR_2026):
    return [occ.start for occ in expand(event, *window)]


def days(event, window=YEAR_2026):
    return [occ.start.date().isoformat() for occ in expand(event, *window)]


# -- event model -----------------------------------------------------------


def test_event_requires_aware_datetimes_and_order():
    with pytest.raises(InvalidEventError):
        Event("x", datetime(2026, 1, 1, 9), datetime(2026, 1, 1, 10))  # naive
    with pytest.raises(InvalidEventError):
        Event("x", datetime(2026, 1, 1, 10, tzinfo=UTC), datetime(2026, 1, 1, 9, tzinfo=UTC))
    with pytest.raises(InvalidEventError):
        Event("  ", datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 1, 2, tzinfo=UTC))
    assert make().uid.endswith("@spanstack")
    assert make().duration == timedelta(hours=1)


def test_all_day_normalizes_to_midnights_exclusive_end():
    event = Event(
        "Holiday",
        datetime(2026, 3, 20, 15, 30, tzinfo=KABUL),
        datetime(2026, 3, 20, 16, 0, tzinfo=KABUL),
        all_day=True,
    )
    assert event.start == datetime(2026, 3, 20, tzinfo=KABUL)
    assert event.end == datetime(2026, 3, 21, tzinfo=KABUL)
    assert event.duration == timedelta(days=1)


def test_non_recurring_expand_overlap_and_exdate():
    event = make()
    assert len(expand(event, *YEAR_2026)) == 1
    later = (datetime(2026, 6, 1, tzinfo=UTC), datetime(2026, 7, 1, tzinfo=UTC))
    assert expand(event, *later) == []
    cancelled = make(exdates=(event.start,))
    assert expand(cancelled, *YEAR_2026) == []


# -- recurrence -------------------------------------------------------------


def test_daily_interval_and_count():
    event = make(rule="FREQ=DAILY;INTERVAL=3;COUNT=4")
    assert days(event) == ["2026-01-05", "2026-01-08", "2026-01-11", "2026-01-14"]


def test_weekly_byday_multiple_days():
    event = make(rule="FREQ=WEEKLY;BYDAY=MO,WE,FR;COUNT=6")
    assert days(event) == [
        "2026-01-05",
        "2026-01-07",
        "2026-01-09",
        "2026-01-12",
        "2026-01-14",
        "2026-01-16",
    ]


def test_weekly_interval_and_default_weekday():
    event = make(rule="FREQ=WEEKLY;INTERVAL=2;COUNT=3")
    assert days(event) == ["2026-01-05", "2026-01-19", "2026-02-02"]


def test_monthly_ordinal_byday():
    second_tuesday = make(
        start=datetime(2026, 1, 13, 10, tzinfo=UTC), rule="FREQ=MONTHLY;BYDAY=2TU;COUNT=4"
    )
    assert days(second_tuesday) == ["2026-01-13", "2026-02-10", "2026-03-10", "2026-04-14"]
    last_friday = make(
        start=datetime(2026, 1, 30, 10, tzinfo=UTC), rule="FREQ=MONTHLY;BYDAY=-1FR;COUNT=3"
    )
    assert days(last_friday) == ["2026-01-30", "2026-02-27", "2026-03-27"]


def test_monthly_plain_byday_and_bymonthday():
    mondays = make(rule="FREQ=MONTHLY;BYDAY=MO;COUNT=6")
    assert days(mondays) == [
        "2026-01-05",
        "2026-01-12",
        "2026-01-19",
        "2026-01-26",
        "2026-02-02",
        "2026-02-09",
    ]
    month_ends = make(rule="FREQ=MONTHLY;BYMONTHDAY=-1;COUNT=4")
    assert days(month_ends) == ["2026-01-31", "2026-02-28", "2026-03-31", "2026-04-30"]


def test_monthly_31st_skips_short_months():
    event = make(start=datetime(2026, 1, 31, 9, tzinfo=UTC), rule="FREQ=MONTHLY;COUNT=4")
    assert days(event) == ["2026-01-31", "2026-03-31", "2026-05-31", "2026-07-31"]


def test_byday_bymonthday_intersection_friday_13th():
    event = make(
        start=datetime(2026, 2, 13, 9, tzinfo=UTC),
        rule="FREQ=MONTHLY;BYDAY=FR;BYMONTHDAY=13;COUNT=3",
    )
    assert days(event) == ["2026-02-13", "2026-03-13", "2026-11-13"]


def test_yearly_and_leap_day_skip():
    event = make(start=datetime(2024, 2, 29, 9, tzinfo=UTC), rule="FREQ=YEARLY;COUNT=3")
    window = (datetime(2024, 1, 1, tzinfo=UTC), datetime(2035, 1, 1, tzinfo=UTC))
    assert days(event, window) == ["2024-02-29", "2028-02-29", "2032-02-29"]


def test_yearly_ordinal_byday_is_nth_of_year():
    # 2026-01-01 is a Thursday; the 20th Thursday of 2026 is May 14.
    event = make(start=datetime(2026, 5, 14, 9, tzinfo=UTC), rule="FREQ=YEARLY;BYDAY=20TH;COUNT=2")
    window = (datetime(2026, 1, 1, tzinfo=UTC), datetime(2029, 1, 1, tzinfo=UTC))
    result = days(event, window)
    assert result[0] == "2026-05-14" and len(result) == 2
    assert all(datetime.fromisoformat(d).weekday() == 3 for d in result)


def test_until_datetime_inclusive_and_date_form():
    by_datetime = make(rule="FREQ=DAILY;UNTIL=20260108T090000Z")
    assert days(by_datetime) == ["2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08"]
    by_date = make(rule="FREQ=DAILY;UNTIL=20260107")
    assert days(by_date) == ["2026-01-05", "2026-01-06", "2026-01-07"]


def test_count_honoured_when_range_starts_later():
    event = make(rule="FREQ=DAILY;COUNT=5")  # Jan 5..9
    window = (datetime(2026, 1, 8, tzinfo=UTC), datetime(2026, 3, 1, tzinfo=UTC))
    assert days(event, window) == ["2026-01-08", "2026-01-09"]


def test_exdate_removes_but_consumes_count():
    event = make(
        rule="FREQ=DAILY;COUNT=4",
        exdates=(datetime(2026, 1, 6, 9, tzinfo=UTC),),
    )
    assert days(event) == ["2026-01-05", "2026-01-07", "2026-01-08"]


def test_unbounded_rule_expands_only_in_range_and_cap_raises():
    event = make(rule="FREQ=DAILY")
    window = (datetime(2026, 2, 1, tzinfo=UTC), datetime(2026, 2, 8, tzinfo=UTC))
    assert len(expand(event, *window)) == 7
    with pytest.raises(ExpansionLimitError):
        expand(event, *YEAR_2026, cap=10)


def test_daily_byday_filter_weekdays_only():
    event = make(rule="FREQ=DAILY;BYDAY=MO,TU,WE,TH,FR;COUNT=7")
    assert days(event) == [
        "2026-01-05",
        "2026-01-06",
        "2026-01-07",
        "2026-01-08",
        "2026-01-09",
        "2026-01-12",
        "2026-01-13",
    ]


def test_rrule_parse_format_round_trip_and_rejections():
    rule = RecurrenceRule.parse("FREQ=MONTHLY;INTERVAL=2;BYDAY=2TU,-1FR;COUNT=6")
    assert rule.freq is Frequency.MONTHLY and rule.interval == 2
    assert RecurrenceRule.parse(rule.to_rrule()) == rule
    until_rule = RecurrenceRule.parse("FREQ=DAILY;UNTIL=20261231T000000Z")
    assert RecurrenceRule.parse(until_rule.to_rrule()) == until_rule
    for bad in [
        "FREQ=HOURLY;COUNT=3",
        "FREQ=DAILY;BYSETPOS=1",
        "FREQ=DAILY;COUNT=3;UNTIL=20260101",
        "FREQ=WEEKLY;BYDAY=2TU",
        "FREQ=DAILY;INTERVAL=0",
        "COUNT=3",
        "FREQ=DAILY;UNTIL=20260101T090000",  # floating UNTIL rejected
        "FREQ=MONTHLY;BYMONTHDAY=0",
    ]:
        with pytest.raises(InvalidRecurrenceError):
            RecurrenceRule.parse(bad)


# -- DST / timezones ----------------------------------------------------------


def test_dst_spring_forward_keeps_wall_time():
    event = Event(
        "Daily 9am",
        datetime(2026, 3, 6, 9, tzinfo=NY),  # EST; DST starts Mar 8 2026
        datetime(2026, 3, 6, 10, tzinfo=NY),
        recurrence=RecurrenceRule.parse("FREQ=DAILY;COUNT=4"),
    )
    occurrences = expand(event, *YEAR_2026)
    assert [o.start.hour for o in occurrences] == [9, 9, 9, 9]
    assert [o.start.utcoffset() for o in occurrences] == [
        timedelta(hours=-5),
        timedelta(hours=-5),
        timedelta(hours=-4),
        timedelta(hours=-4),
    ]
    assert occurrences[2].start.astimezone(UTC).hour == 13


def test_dst_fall_back_keeps_wall_time():
    event = Event(
        "Daily 9am",
        datetime(2026, 10, 30, 9, tzinfo=NY),  # EDT; DST ends Nov 1 2026
        datetime(2026, 10, 30, 10, tzinfo=NY),
        recurrence=RecurrenceRule.parse("FREQ=DAILY;COUNT=4"),
    )
    occurrences = expand(event, *YEAR_2026)
    assert [o.start.utcoffset() for o in occurrences] == [
        timedelta(hours=-4),
        timedelta(hours=-4),
        timedelta(hours=-5),
        timedelta(hours=-5),
    ]


def test_weekly_across_dst_and_exdate_in_other_tz():
    event = Event(
        "Mon 9am NY",
        datetime(2026, 3, 2, 9, tzinfo=NY),
        datetime(2026, 3, 2, 10, tzinfo=NY),
        recurrence=RecurrenceRule.parse("FREQ=WEEKLY;COUNT=3"),
        exdates=(datetime(2026, 3, 9, 13, tzinfo=UTC),),  # Mar 9 09:00 EDT
    )
    assert days(event) == ["2026-03-02", "2026-03-16"]


# -- iCalendar ----------------------------------------------------------------


def test_ics_round_trip_full_event():
    event = Event(
        title="Standup, daily; sync",
        start=datetime(2026, 12, 21, 9, 0, tzinfo=KABUL),
        end=datetime(2026, 12, 21, 9, 30, tzinfo=KABUL),
        location="Office; Room 2",
        description="Line one\nLine two \\ backslash",
        uid="standup-1@example.com",
        recurrence=RecurrenceRule.parse("FREQ=WEEKLY;BYDAY=MO,WE;COUNT=10"),
        exdates=(datetime(2026, 12, 23, 9, 0, tzinfo=KABUL),),
        reminders=(Reminder(offset=timedelta(minutes=15)),),
    )
    ics = to_ics([event], dtstamp=datetime(2026, 12, 1, tzinfo=UTC))
    assert "\r\n" in ics and "DTSTART;TZID=Asia/Kabul:20261221T090000" in ics
    assert "SUMMARY:Standup\\, daily\\; sync" in ics
    (parsed,) = parse_ics(ics)
    assert parsed.title == event.title
    assert parsed.start == event.start and parsed.end == event.end
    assert parsed.location == event.location
    assert parsed.description == event.description
    assert parsed.uid == event.uid
    assert parsed.recurrence == event.recurrence
    assert parsed.exdates == event.exdates
    assert parsed.reminders == event.reminders


def test_ics_all_day_round_trip():
    event = Event(
        "Nowruz",
        datetime(2026, 3, 20, tzinfo=KABUL),
        datetime(2026, 3, 21, tzinfo=KABUL),
        all_day=True,
        uid="nowruz@example.com",
    )
    ics = to_ics([event])
    assert "DTSTART;VALUE=DATE:20260320" in ics
    (parsed,) = parse_ics(ics)
    assert parsed.all_day and parsed.title == "Nowruz"
    assert parsed.start.date() == date(2026, 3, 20)
    assert parsed.duration == timedelta(days=1)


def test_ics_folding_long_unicode_lines():
    long_title = "جلسه " * 40  # long multi-byte title forces folding
    event = make(title=long_title.strip())
    ics = to_ics([event])
    assert all(len(line.encode("utf-8")) <= 75 for line in ics.split("\r\n"))
    (parsed,) = parse_ics(ics)
    assert parsed.title == long_title.strip()
    assert fold_line("x" * 200)[1].startswith(" ")


def test_ics_import_external_subset():
    text = (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n"
        "BEGIN:VTIMEZONE\r\nTZID:America/New_York\r\nEND:VTIMEZONE\r\n"
        "BEGIN:VEVENT\r\nUID:abc@x\r\nDTSTAMP:20260101T000000Z\r\n"
        "DTSTART;TZID=America/New_York:20260306T090000\r\n"
        "DURATION:PT90M\r\nSUMMARY:Imported\\, event\r\n"
        "RRULE:FREQ=DAILY;COUNT=3\r\n"
        "EXDATE;TZID=America/New_York:20260307T090000\r\n"
        "BEGIN:VALARM\r\nACTION:DISPLAY\r\nTRIGGER:-PT10M\r\nEND:VALARM\r\n"
        "END:VEVENT\r\nEND:VCALENDAR\r\n"
    )
    (event,) = parse_ics(text)
    assert event.title == "Imported, event"
    assert event.duration == timedelta(minutes=90)
    assert event.reminders[0].offset == timedelta(minutes=10)
    assert days(event) == ["2026-03-06", "2026-03-08"]


def test_ics_import_rejects_malformed():
    with pytest.raises(ICalendarError):
        parse_ics("BEGIN:VEVENT\r\nSUMMARY:No start\r\nEND:VEVENT\r\n")
    with pytest.raises(ICalendarError):
        parse_ics("BEGIN:VEVENT\r\nDTSTART:20260101T090000Z\r\n")  # unterminated
    with pytest.raises(ICalendarError):
        parse_ics(
            "BEGIN:VEVENT\r\nDTSTART:20260101T090000Z\r\nDTEND:20260101T100000Z\r\n"
            "RRULE:FREQ=DAILY;BYHOUR=9\r\nEND:VEVENT\r\n"
        )


# -- availability & reminders ---------------------------------------------------


def test_busy_merge_clip_and_free_slots():
    day = datetime(2026, 1, 5, tzinfo=UTC)
    busy = [
        (day.replace(hour=9), day.replace(hour=10)),
        (day.replace(hour=9, minute=30), day.replace(hour=11)),
        (day.replace(hour=13), day.replace(hour=14)),
        (day.replace(hour=23), day + timedelta(days=2)),  # clipped
    ]
    merged = busy_intervals(busy, day, day + timedelta(days=1))
    assert merged == [
        TimeInterval(day.replace(hour=9), day.replace(hour=11)),
        TimeInterval(day.replace(hour=13), day.replace(hour=14)),
        TimeInterval(day.replace(hour=23), day + timedelta(days=1)),
    ]
    free = find_free_slots(
        busy, day.replace(hour=8), day.replace(hour=18), min_duration=timedelta(hours=2)
    )
    assert free == [
        TimeInterval(day.replace(hour=11), day.replace(hour=13)),
        TimeInterval(day.replace(hour=14), day.replace(hour=18)),
    ]
    assert is_free(busy, day.replace(hour=11), day.replace(hour=13))
    assert not is_free(busy, day.replace(hour=10), day.replace(hour=12))
    assert merge_intervals([]) == []


def test_free_slots_with_recurring_event():
    event = make(rule="FREQ=DAILY;COUNT=3")  # 09:00-10:00 Jan 5,6,7
    window = (datetime(2026, 1, 5, tzinfo=UTC), datetime(2026, 1, 8, tzinfo=UTC))
    busy = busy_intervals([event], *window)
    assert len(busy) == 3
    free = find_free_slots([event], *window, min_duration=timedelta(hours=12))
    assert free[0] == TimeInterval(
        datetime(2026, 1, 5, 10, tzinfo=UTC), datetime(2026, 1, 6, 9, tzinfo=UTC)
    )


def test_due_reminders_window():
    event = make(
        rule="FREQ=DAILY;COUNT=3",
        reminders=(Reminder(offset=timedelta(minutes=15)), Reminder(offset=timedelta(hours=1))),
    )
    window = (datetime(2026, 1, 6, 0, tzinfo=UTC), datetime(2026, 1, 7, 0, tzinfo=UTC))
    due = due_reminders([event], *window)
    assert [d.remind_at for d in due] == [
        datetime(2026, 1, 6, 8, 0, tzinfo=UTC),
        datetime(2026, 1, 6, 8, 45, tzinfo=UTC),
    ]
    assert all(d.occurrence_start == datetime(2026, 1, 6, 9, tzinfo=UTC) for d in due)
    assert due_reminders([make()], *window) == []  # no reminders configured
