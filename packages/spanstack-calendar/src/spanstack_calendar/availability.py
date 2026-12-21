"""Availability: busy-interval merging and free-slot search."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from .errors import InvalidEventError
from .event import DEFAULT_EXPANSION_CAP, Event, Occurrence, _require_aware


@dataclass(frozen=True, order=True)
class TimeInterval:
    """A half-open ``[start, end)`` interval of timezone-aware datetimes."""

    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        _require_aware(self.start, "interval start")
        _require_aware(self.end, "interval end")
        if self.end <= self.start:
            raise InvalidEventError("interval end must be after start")

    @property
    def duration(self) -> timedelta:
        return self.end - self.start

    def overlaps(self, other: TimeInterval) -> bool:
        return self.start < other.end and other.start < self.end


def _to_intervals(
    items: Iterable[TimeInterval | Occurrence | Event | tuple[datetime, datetime]],
    range_start: datetime,
    range_end: datetime,
    cap: int,
) -> list[TimeInterval]:
    out: list[TimeInterval] = []
    for item in items:
        if isinstance(item, Event):
            out.extend(
                TimeInterval(occ.start, occ.end)
                for occ in item.occurrences(range_start, range_end, cap=cap)
            )
        elif isinstance(item, (TimeInterval, Occurrence)):
            out.append(TimeInterval(item.start, item.end))
        else:
            start, end = item
            out.append(TimeInterval(start, end))
    return out


def merge_intervals(intervals: Iterable[TimeInterval]) -> list[TimeInterval]:
    """Merge overlapping or touching intervals, sorted by start."""
    merged: list[TimeInterval] = []
    for interval in sorted(intervals):
        if merged and interval.start <= merged[-1].end:
            if interval.end > merged[-1].end:
                merged[-1] = TimeInterval(merged[-1].start, interval.end)
        else:
            merged.append(interval)
    return merged


def busy_intervals(
    items: Iterable[TimeInterval | Occurrence | Event | tuple[datetime, datetime]],
    range_start: datetime,
    range_end: datetime,
    *,
    cap: int = DEFAULT_EXPANSION_CAP,
) -> list[TimeInterval]:
    """Merged busy time within ``[range_start, range_end)``, clipped to it.

    Items may be events (recurring ones are expanded), occurrences,
    intervals or ``(start, end)`` tuples.
    """
    _require_aware(range_start, "range_start")
    _require_aware(range_end, "range_end")
    if range_end <= range_start:
        raise InvalidEventError("range_end must be after range_start")
    clipped = []
    for interval in _to_intervals(items, range_start, range_end, cap):
        start, end = max(interval.start, range_start), min(interval.end, range_end)
        if end > start:
            clipped.append(TimeInterval(start, end))
    return merge_intervals(clipped)


def find_free_slots(
    items: Iterable[TimeInterval | Occurrence | Event | tuple[datetime, datetime]],
    range_start: datetime,
    range_end: datetime,
    *,
    min_duration: timedelta = timedelta(0),
    cap: int = DEFAULT_EXPANSION_CAP,
) -> list[TimeInterval]:
    """Free gaps of at least ``min_duration`` inside the range, in order."""
    if min_duration < timedelta(0):
        raise InvalidEventError("min_duration must not be negative")
    free: list[TimeInterval] = []
    cursor = range_start
    for busy in busy_intervals(items, range_start, range_end, cap=cap):
        if busy.start > cursor and busy.start - cursor >= min_duration:
            free.append(TimeInterval(cursor, busy.start))
        cursor = max(cursor, busy.end)
    if range_end > cursor and range_end - cursor >= min_duration:
        free.append(TimeInterval(cursor, range_end))
    return free


def is_free(
    items: Iterable[TimeInterval | Occurrence | Event | tuple[datetime, datetime]],
    start: datetime,
    end: datetime,
    *,
    cap: int = DEFAULT_EXPANSION_CAP,
) -> bool:
    """True when nothing in ``items`` overlaps ``[start, end)``."""
    return not busy_intervals(items, start, end, cap=cap)
