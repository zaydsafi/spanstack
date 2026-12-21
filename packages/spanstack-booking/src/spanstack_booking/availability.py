"""Availability: weekly schedule plus per-date overrides / blackouts.

Windows are local wall-clock times in the resource's timezone. A date
override *replaces* the weekly windows for that date; an override of
``None`` (or an empty tuple) is a blackout — the resource is closed that
day regardless of the weekly schedule.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from itertools import pairwise
from typing import cast

from ._util import require_aware
from .errors import InvalidAvailabilityError
from .resources import Resource


@dataclass(frozen=True, order=True)
class TimeWindow:
    """A same-day local window, e.g. 09:00-17:00. End must be after start."""

    start: time
    end: time

    def __post_init__(self) -> None:
        for label, value in (("start", self.start), ("end", self.end)):
            if not isinstance(value, time):
                raise InvalidAvailabilityError(f"window {label} must be a datetime.time")
            if value.tzinfo is not None:
                raise InvalidAvailabilityError(
                    f"window {label} must be a naive wall-clock time; "
                    "the resource timezone supplies the zone"
                )
        if self.end <= self.start:
            raise InvalidAvailabilityError(
                f"window end ({self.end}) must be after start ({self.start}); "
                "overnight windows are not supported"
            )

    @classmethod
    def parse(cls, text: str) -> TimeWindow:
        """Parse ``'09:00-17:00'`` (seconds optional)."""
        try:
            start_text, end_text = text.split("-", 1)
            return cls(time.fromisoformat(start_text.strip()), time.fromisoformat(end_text.strip()))
        except (ValueError, AttributeError):
            raise InvalidAvailabilityError(f"cannot parse time window: {text!r}") from None

    @property
    def duration(self) -> timedelta:
        anchor = date(2000, 1, 1)
        return datetime.combine(anchor, self.end) - datetime.combine(anchor, self.start)


def _checked_windows(windows: object, what: str) -> tuple[TimeWindow, ...]:
    if windows is None:
        return ()
    out = tuple(
        w if isinstance(w, TimeWindow) else TimeWindow.parse(cast(str, w))
        for w in cast(Iterable[object], windows)
    )
    ordered = tuple(sorted(out))
    for previous, current in pairwise(ordered):
        if current.start < previous.end:
            raise InvalidAvailabilityError(f"overlapping windows in {what}: {previous} / {current}")
    return ordered


@dataclass
class Availability:
    """Weekly windows (weekday 0=Monday .. 6=Sunday) plus date overrides."""

    resource_id: str
    weekly: dict[int, tuple[TimeWindow, ...]] = field(default_factory=dict)
    overrides: dict[date, tuple[TimeWindow, ...] | None] = field(default_factory=dict)

    def __post_init__(self) -> None:
        weekly: dict[int, tuple[TimeWindow, ...]] = {}
        for weekday, windows in self.weekly.items():
            if isinstance(weekday, bool) or not isinstance(weekday, int) or not 0 <= weekday <= 6:
                raise InvalidAvailabilityError(f"weekday must be 0..6, got {weekday!r}")
            weekly[weekday] = _checked_windows(windows, f"weekday {weekday}")
        self.weekly = weekly
        overrides: dict[date, tuple[TimeWindow, ...] | None] = {}
        for day, override_windows in self.overrides.items():
            if not isinstance(day, date) or isinstance(day, datetime):
                raise InvalidAvailabilityError(f"override key must be a date, got {day!r}")
            checked: tuple[TimeWindow, ...] | None = (
                None if override_windows is None else _checked_windows(override_windows, str(day))
            )
            overrides[day] = checked
        self.overrides = overrides

    # -- mutation helpers ------------------------------------------------------
    def set_weekly(self, weekday: int, windows: object) -> None:
        if isinstance(weekday, bool) or not isinstance(weekday, int) or not 0 <= weekday <= 6:
            raise InvalidAvailabilityError(f"weekday must be 0..6, got {weekday!r}")
        self.weekly[weekday] = _checked_windows(windows, f"weekday {weekday}")

    def set_override(self, day: date, windows: object) -> None:
        """Replace one date's windows (``None``/empty = blackout)."""
        self.overrides[day] = None if windows is None else _checked_windows(windows, str(day))

    def blackout(self, day: date) -> None:
        self.overrides[day] = None

    def clear_override(self, day: date) -> None:
        self.overrides.pop(day, None)

    # -- queries -----------------------------------------------------------------
    def is_blackout(self, day: date) -> bool:
        return day in self.overrides and not self.overrides[day]

    def windows_for(self, day: date) -> tuple[TimeWindow, ...]:
        """Windows in force on ``day`` (override wins over weekly)."""
        if day in self.overrides:
            return self.overrides[day] or ()
        return self.weekly.get(day.weekday(), ())

    def intervals_for(self, day: date, resource: Resource) -> list[tuple[datetime, datetime]]:
        """Concrete aware ``(start, end)`` intervals for ``day`` in the resource tz."""
        tz = resource.tz
        return [
            (datetime.combine(day, w.start, tzinfo=tz), datetime.combine(day, w.end, tzinfo=tz))
            for w in self.windows_for(day)
        ]

    def contains(self, resource: Resource, start: datetime, end: datetime) -> bool:
        """True when ``[start, end)`` fits inside one window on its local date.

        Appointments spanning local midnight are never contained (windows
        are same-day), so they fail this check.
        """
        require_aware(start, "start")
        require_aware(end, "end")
        local_start = start.astimezone(resource.tz)
        local_end = end.astimezone(resource.tz)
        if local_start.date() != local_end.date() and not (
            local_end.time() == time(0, 0)
            and local_end.date() == local_start.date() + timedelta(days=1)
        ):
            return False
        return any(
            window_start <= local_start and local_end <= window_end
            for window_start, window_end in self.intervals_for(local_start.date(), resource)
        )
