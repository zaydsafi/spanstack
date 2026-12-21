"""The Event model, occurrences, reminders and range expansion."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .errors import ExpansionLimitError, InvalidEventError
from .recurrence import RecurrenceRule

DEFAULT_EXPANSION_CAP = 1000


def _require_aware(value: datetime, what: str) -> None:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise InvalidEventError(f"{what} must be a timezone-aware datetime, got {value!r}")


@dataclass(frozen=True)
class Reminder:
    """A reminder firing ``offset`` before an occurrence starts.

    ``offset`` may be zero (at start) or negative (after start).
    """

    offset: timedelta = timedelta(minutes=15)
    action: str = "DISPLAY"

    def __post_init__(self) -> None:
        if not isinstance(self.offset, timedelta):
            raise InvalidEventError(f"reminder offset must be a timedelta, got {self.offset!r}")
        if not self.action or any(c in self.action for c in "\r\n"):
            raise InvalidEventError(f"invalid reminder action: {self.action!r}")


@dataclass(frozen=True)
class Event:
    """A calendar event. ``start``/``end`` must be timezone-aware.

    All-day events are normalized to local midnights; ``end`` is exclusive
    (a one-day event on Jan 1 runs Jan 1 00:00 to Jan 2 00:00), matching
    iCalendar ``VALUE=DATE`` semantics.
    """

    title: str
    start: datetime
    end: datetime
    all_day: bool = False
    location: str = ""
    description: str = ""
    uid: str = field(default_factory=lambda: f"{uuid.uuid4().hex}@spanstack")
    recurrence: RecurrenceRule | None = None
    exdates: tuple[datetime, ...] = ()
    reminders: tuple[Reminder, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.title, str) or not self.title.strip():
            raise InvalidEventError("event title must be a non-empty string")
        _require_aware(self.start, "start")
        _require_aware(self.end, "end")
        if self.all_day:
            start = self.start.replace(hour=0, minute=0, second=0, microsecond=0)
            end = self.end.replace(hour=0, minute=0, second=0, microsecond=0)
            if end <= start:
                end = start + timedelta(days=1)
            object.__setattr__(self, "start", start)
            object.__setattr__(self, "end", end)
        elif self.end <= self.start:
            raise InvalidEventError(f"event end ({self.end}) must be after start ({self.start})")
        if not self.uid or any(c in self.uid for c in "\r\n"):
            raise InvalidEventError(f"invalid uid: {self.uid!r}")
        object.__setattr__(self, "exdates", tuple(self.exdates))
        for exdate in self.exdates:
            _require_aware(exdate, "exdate")
        object.__setattr__(
            self,
            "reminders",
            tuple(r if isinstance(r, Reminder) else Reminder(offset=r) for r in self.reminders),
        )

    @property
    def duration(self) -> timedelta:
        return self.end - self.start

    def occurrences(
        self,
        range_start: datetime,
        range_end: datetime,
        *,
        cap: int = DEFAULT_EXPANSION_CAP,
    ) -> list[Occurrence]:
        """Occurrences overlapping ``[range_start, range_end)``; see :func:`expand`."""
        return expand(self, range_start, range_end, cap=cap)


@dataclass(frozen=True)
class Occurrence:
    """One concrete instance of an event (recurring or not)."""

    event: Event
    start: datetime
    end: datetime

    @property
    def title(self) -> str:
        return self.event.title

    @property
    def duration(self) -> timedelta:
        return self.end - self.start

    def overlaps(self, range_start: datetime, range_end: datetime) -> bool:
        return self.start < range_end and self.end > range_start


def expand(
    event: Event,
    range_start: datetime,
    range_end: datetime,
    *,
    cap: int = DEFAULT_EXPANSION_CAP,
) -> list[Occurrence]:
    """Expand ``event`` into occurrences overlapping ``[range_start, range_end)``.

    Non-recurring events yield themselves if they overlap. Recurring events
    are generated from DTSTART (so COUNT/UNTIL are honoured even when the
    range starts later) and EXDATEs are removed. Raises
    :class:`ExpansionLimitError` if more than ``cap`` occurrences fall in
    the range, rather than silently truncating.
    """
    _require_aware(range_start, "range_start")
    _require_aware(range_end, "range_end")
    if range_end <= range_start:
        raise InvalidEventError("range_end must be after range_start")
    if cap < 1:
        raise InvalidEventError(f"cap must be >= 1, got {cap}")
    duration = event.duration
    if event.recurrence is None:
        occurrence = Occurrence(event=event, start=event.start, end=event.end)
        excluded = any(ex == event.start for ex in event.exdates)
        return [occurrence] if occurrence.overlaps(range_start, range_end) and not excluded else []
    out: list[Occurrence] = []
    starts = event.recurrence.iter_starts(event.start, exdates=event.exdates, not_after=range_end)
    for start in starts:
        if start >= range_end:
            break
        end = start + duration
        if end <= range_start:
            continue
        out.append(Occurrence(event=event, start=start, end=end))
        if len(out) > cap:
            raise ExpansionLimitError(
                f"expansion of {event.title!r} exceeded cap of {cap} occurrences in range"
            )
    return out


@dataclass(frozen=True)
class DueReminder:
    """A reminder whose fire time falls in a queried window."""

    event: Event
    occurrence_start: datetime
    remind_at: datetime
    reminder: Reminder


def due_reminders(
    events: list[Event] | tuple[Event, ...],
    window_start: datetime,
    window_end: datetime,
    *,
    cap: int = DEFAULT_EXPANSION_CAP,
) -> list[DueReminder]:
    """Reminders firing in ``[window_start, window_end)``, sorted by fire time.

    This is a query hook only: scheduling/delivery is the caller's job.
    """
    _require_aware(window_start, "window_start")
    _require_aware(window_end, "window_end")
    if window_end <= window_start:
        raise InvalidEventError("window_end must be after window_start")
    out: list[DueReminder] = []
    for event in events:
        if not event.reminders:
            continue
        offsets = [r.offset for r in event.reminders]
        # Occurrences that could fire in the window start in
        # [window_start + min_offset, window_end + max_offset).
        search_start = window_start + min(offsets) - event.duration
        search_end = window_end + max(offsets)
        for occurrence in expand(event, search_start, search_end, cap=cap):
            for reminder in event.reminders:
                remind_at = occurrence.start - reminder.offset
                if window_start <= remind_at < window_end:
                    out.append(
                        DueReminder(
                            event=event,
                            occurrence_start=occurrence.start,
                            remind_at=remind_at,
                            reminder=reminder,
                        )
                    )
    out.sort(key=lambda due: (due.remind_at, due.event.uid))
    return out
