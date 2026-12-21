# Calendar (`spanstack-calendar`)

Status: **SUBSET (RRULE)** (0.17.0-alpha). Package README is the source; mirrored here.

Events, recurrence, iCalendar and free/busy for Spanstack. Stdlib-only,
no network. All datetimes must be timezone-aware.

```python
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from spanstack_calendar import Event, RecurrenceRule, Reminder, expand, to_ics, parse_ics
from spanstack_calendar import busy_intervals, find_free_slots, due_reminders

kabul = ZoneInfo("Asia/Kabul")
standup = Event(
    title="Standup",
    start=datetime(2026, 12, 21, 9, 0, tzinfo=kabul),  # a Monday
    end=datetime(2026, 12, 21, 9, 30, tzinfo=kabul),
    location="Office; Room 2",
    recurrence=RecurrenceRule.parse("FREQ=WEEKLY;BYDAY=MO,WE;COUNT=10"),
    reminders=(Reminder(offset=timedelta(minutes=15)),),
)
occurrences = expand(
    standup, datetime(2026, 12, 21, tzinfo=kabul), datetime(2027, 1, 31, tzinfo=kabul)
)
ics = to_ics([standup])  # VCALENDAR text, CRLF + folded lines
events = parse_ics(ics)  # round-trips title/times/rule/exdates/alarms
free = find_free_slots(
    [standup],
    occurrences[0].start,
    occurrences[0].start + timedelta(hours=4),
    min_duration=timedelta(hours=1),
)
due = due_reminders([standup], occurrences[0].start - timedelta(hours=1), occurrences[0].start)
```

## Model

- `Event(title, start, end, all_day=False, location="", description="",
  uid=<generated>, recurrence=None, exdates=(), reminders=())` — immutable.
  All-day events normalize to local midnights with an exclusive end
  (Jan 1 → Jan 2 is one day), matching iCalendar `VALUE=DATE`.
- `expand(event, range_start, range_end, cap=1000)` returns `Occurrence`s
  overlapping `[range_start, range_end)`. Generation always starts at
  DTSTART, so `COUNT`/`UNTIL` hold even when the range starts later.
  Exceeding `cap` raises `ExpansionLimitError` (no silent truncation).
- `busy_intervals` / `find_free_slots` / `is_free` accept events (expanded),
  occurrences, `TimeInterval`s or `(start, end)` tuples; busy time is
  merged and clipped to the range.
- `due_reminders(events, window_start, window_end)` is a query hook for
  reminders firing in the window; scheduling/delivery is the caller's job.

## RRULE subset (RFC 5545)

| Part | Support |
|---|---|
| `FREQ` | `DAILY`, `WEEKLY`, `MONTHLY`, `YEARLY` |
| `INTERVAL` | yes (≥ 1) |
| `COUNT` | yes; counts from DTSTART, EXDATE-removed occurrences included |
| `UNTIL` | yes, inclusive; UTC datetime (`…Z`) or plain date; not with `COUNT` |
| `BYDAY` plain (`MO,WE`) | DAILY: filter · WEEKLY: days in week · MONTHLY: every such weekday in month · YEARLY: every such weekday in year |
| `BYDAY` ordinal (`2TU`, `-1FR`) | MONTHLY: nth/last of month · YEARLY: nth/last of year · rejected for DAILY/WEEKLY |
| `BYMONTHDAY` (`1,15,-1`) | MONTHLY/YEARLY: expand (negative counts from month end) · DAILY/WEEKLY: filter |
| `BYDAY` + `BYMONTHDAY` | MONTHLY/YEARLY: intersection (RFC "Friday the 13th") |
| `EXDATE` | yes, on the event (exceptions); still consume `COUNT` |
| `WKST`, `BYSETPOS`, `BYWEEKNO`, `BYYEARDAY`, `BYMONTH`, `BYHOUR`/`BYMINUTE`/`BYSECOND`, `BYEASTER` | **not supported** — parse raises `InvalidRecurrenceError` |

Rules of the road:

- Weeks start Monday. DTSTART should match the rule (occurrences are the
  rule-matching datetimes ≥ DTSTART; DTSTART is not force-included).
- Invalid dates are skipped, never clamped: monthly on the 31st skips
  short months; Feb 29 yearly skips non-leap years.
- Occurrences keep DTSTART's wall-clock time in its tzinfo: a 09:00
  `America/New_York` event stays 09:00 local across DST (UTC offset
  changes). A time inside the spring-forward gap gets the pre-transition
  offset (`zoneinfo` fold=0); an ambiguous fall-back time is the first
  (DST) instance.
- `RecurrenceRule.parse("FREQ=MONTHLY;BYDAY=2TU;COUNT=6")` and
  `rule.to_rrule()` round-trip.

## iCalendar (.ics)

Export: `VCALENDAR`/`VEVENT` with UID, DTSTAMP, DTSTART/DTEND (`TZID=` for
named zones, UTC `Z` otherwise, `VALUE=DATE` all-day), SUMMARY, LOCATION,
DESCRIPTION, RRULE, EXDATE, VALARM/TRIGGER for reminders. TEXT escaping
(`\` `;` `,` newline) and 75-octet UTF-8-safe line folding, CRLF endings.

Import: unfolds, reads VEVENTs (VTIMEZONE and other components skipped,
unknown properties ignored), same subset plus `DURATION` when `DTEND` is
absent. Floating datetimes (no TZID/Z) are read as UTC. Absolute
`TRIGGER;VALUE=DATE-TIME` alarms and RRULE parts outside the subset raise
`ICalendarError`.
