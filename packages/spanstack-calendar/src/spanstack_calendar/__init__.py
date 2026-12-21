"""Spanstack Calendar: events, RRULE-subset recurrence, .ics, free/busy."""

from .availability import TimeInterval, busy_intervals, find_free_slots, is_free, merge_intervals
from .errors import (
    CalendarError,
    ExpansionLimitError,
    ICalendarError,
    InvalidEventError,
    InvalidRecurrenceError,
)
from .event import (
    DEFAULT_EXPANSION_CAP,
    DueReminder,
    Event,
    Occurrence,
    Reminder,
    due_reminders,
    expand,
)
from .ical import escape_text, fold_line, parse_ics, to_ics, unescape_text, unfold_lines
from .recurrence import DaySpec, Frequency, RecurrenceRule

__version__ = "0.17.0-alpha"

__all__ = [
    "DEFAULT_EXPANSION_CAP",
    "CalendarError",
    "DaySpec",
    "DueReminder",
    "Event",
    "ExpansionLimitError",
    "Frequency",
    "ICalendarError",
    "InvalidEventError",
    "InvalidRecurrenceError",
    "Occurrence",
    "RecurrenceRule",
    "Reminder",
    "TimeInterval",
    "__version__",
    "busy_intervals",
    "due_reminders",
    "escape_text",
    "expand",
    "find_free_slots",
    "fold_line",
    "is_free",
    "merge_intervals",
    "parse_ics",
    "to_ics",
    "unescape_text",
    "unfold_lines",
]
