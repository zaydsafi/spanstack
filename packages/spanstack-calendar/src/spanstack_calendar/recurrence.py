"""Recurrence rules: a documented subset of RFC 5545 RRULE.

Supported: ``FREQ`` (DAILY/WEEKLY/MONTHLY/YEARLY), ``INTERVAL``, ``COUNT``,
``UNTIL``, ``BYDAY`` (plain weekdays; ordinal forms like ``2TU`` / ``-1FR``
for MONTHLY and YEARLY), ``BYMONTHDAY`` (including negative, e.g. ``-1``),
and ``EXDATE`` exceptions (carried on the event, not the rule).
Anything else (``BYSETPOS``, ``BYWEEKNO``, ``BYYEARDAY``, ``BYMONTH``,
``BYHOUR``..., ``WKST``) raises :class:`InvalidRecurrenceError` when parsed.

Semantics follow RFC 5545 for the supported parts:

- Weeks start on Monday (no ``WKST``).
- ``COUNT`` counts occurrences generated from DTSTART, including ones later
  removed by ``EXDATE``; ``COUNT`` and ``UNTIL`` may not both be present.
- ``UNTIL`` is inclusive. A datetime UNTIL must be timezone-aware; a plain
  ``date`` UNTIL includes occurrences starting on that date.
- When both ``BYDAY`` and ``BYMONTHDAY`` are present with MONTHLY/YEARLY,
  candidates must match both (the RFC "Friday the 13th" example). With
  DAILY/WEEKLY they act as filters.
- Invalid dates are skipped, never clamped (Jan 31 monthly skips February;
  Feb 29 yearly skips non-leap years).
- Occurrences keep DTSTART's wall-clock time in DTSTART's tzinfo, so a
  09:00 America/New_York event stays 09:00 local across DST transitions
  (its UTC offset changes). A wall time inside a spring-forward gap gets
  the pre-transition offset (``zoneinfo`` fold=0 behaviour); an ambiguous
  fall-back time uses the first (DST) instance.
"""

from __future__ import annotations

import calendar as _calendar
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from enum import Enum

from .errors import ExpansionLimitError, InvalidRecurrenceError

_WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
_DAY_SPEC_RE = re.compile(r"^([+-]?\d{1,2})?(MO|TU|WE|TH|FR|SA|SU)$")
_SUPPORTED_KEYS = {"FREQ", "INTERVAL", "COUNT", "UNTIL", "BYDAY", "BYMONTHDAY"}


class Frequency(Enum):
    DAILY = "DAILY"
    WEEKLY = "WEEKLY"
    MONTHLY = "MONTHLY"
    YEARLY = "YEARLY"


@dataclass(frozen=True)
class DaySpec:
    """One BYDAY entry: a weekday (Mon=0..Sun=6) with optional ordinal.

    ``ordinal`` is 1..53 / -53..-1 (e.g. ``2`` = second such weekday of the
    month for MONTHLY, of the year for YEARLY; ``-1`` = last). ``None``
    means every such weekday in the period.
    """

    weekday: int
    ordinal: int | None = None

    def __post_init__(self) -> None:
        if not 0 <= self.weekday <= 6:
            raise InvalidRecurrenceError(f"weekday must be 0..6, got {self.weekday}")
        if self.ordinal is not None and not (1 <= abs(self.ordinal) <= 53):
            raise InvalidRecurrenceError(f"BYDAY ordinal out of range: {self.ordinal}")

    @classmethod
    def parse(cls, text: str) -> DaySpec:
        match = _DAY_SPEC_RE.match(text.strip().upper())
        if not match:
            raise InvalidRecurrenceError(f"invalid BYDAY entry: {text!r}")
        ordinal = int(match.group(1)) if match.group(1) else None
        return cls(weekday=_WEEKDAYS.index(match.group(2)), ordinal=ordinal)

    def __str__(self) -> str:
        prefix = "" if self.ordinal is None else str(self.ordinal)
        return f"{prefix}{_WEEKDAYS[self.weekday]}"


def _is_aware(value: datetime) -> bool:
    return value.tzinfo is not None and value.utcoffset() is not None


@dataclass(frozen=True)
class RecurrenceRule:
    """An RRULE-subset recurrence rule (see module docstring)."""

    freq: Frequency
    interval: int = 1
    count: int | None = None
    until: datetime | date | None = None
    byday: tuple[DaySpec, ...] = ()
    bymonthday: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        if isinstance(self.freq, str):  # tolerate "WEEKLY" etc.
            try:
                object.__setattr__(self, "freq", Frequency(self.freq.upper()))
            except ValueError:
                raise InvalidRecurrenceError(f"unsupported FREQ: {self.freq!r}") from None
        object.__setattr__(
            self,
            "byday",
            tuple(d if isinstance(d, DaySpec) else DaySpec.parse(str(d)) for d in self.byday),
        )
        object.__setattr__(self, "bymonthday", tuple(int(d) for d in self.bymonthday))
        if self.interval < 1:
            raise InvalidRecurrenceError(f"INTERVAL must be >= 1, got {self.interval}")
        if self.count is not None and self.count < 1:
            raise InvalidRecurrenceError(f"COUNT must be >= 1, got {self.count}")
        if self.count is not None and self.until is not None:
            raise InvalidRecurrenceError("COUNT and UNTIL must not both be present")
        if isinstance(self.until, datetime) and not _is_aware(self.until):
            raise InvalidRecurrenceError("UNTIL datetime must be timezone-aware")
        for monthday in self.bymonthday:
            if monthday == 0 or abs(monthday) > 31:
                raise InvalidRecurrenceError(f"BYMONTHDAY out of range: {monthday}")
        if self.freq in (Frequency.DAILY, Frequency.WEEKLY):
            for spec in self.byday:
                if spec.ordinal is not None:
                    raise InvalidRecurrenceError(
                        f"ordinal BYDAY ({spec}) is only supported with MONTHLY/YEARLY"
                    )

    # -- RRULE text ------------------------------------------------------

    @classmethod
    def parse(cls, text: str) -> RecurrenceRule:
        """Parse an RRULE value, e.g. ``FREQ=MONTHLY;BYDAY=2TU;COUNT=6``."""
        parts: dict[str, str] = {}
        for chunk in text.strip().split(";"):
            if not chunk:
                continue
            if "=" not in chunk:
                raise InvalidRecurrenceError(f"invalid RRULE part: {chunk!r}")
            key, _, value = chunk.partition("=")
            key = key.strip().upper()
            if key not in _SUPPORTED_KEYS:
                raise InvalidRecurrenceError(
                    f"unsupported RRULE part {key!r} (subset: {sorted(_SUPPORTED_KEYS)})"
                )
            if key in parts:
                raise InvalidRecurrenceError(f"duplicate RRULE part: {key}")
            parts[key] = value.strip()
        if "FREQ" not in parts:
            raise InvalidRecurrenceError("RRULE requires FREQ")
        try:
            freq = Frequency(parts["FREQ"].upper())
        except ValueError:
            raise InvalidRecurrenceError(f"unsupported FREQ: {parts['FREQ']!r}") from None

        def _int(key: str) -> int | None:
            if key not in parts:
                return None
            try:
                return int(parts[key])
            except ValueError:
                raise InvalidRecurrenceError(f"{key} must be an integer: {parts[key]!r}") from None

        until: datetime | date | None = None
        if "UNTIL" in parts:
            until = _parse_until(parts["UNTIL"])
        byday = tuple(DaySpec.parse(d) for d in parts.get("BYDAY", "").split(",") if d)
        bymonthday: tuple[int, ...] = ()
        if parts.get("BYMONTHDAY"):
            try:
                bymonthday = tuple(int(d) for d in parts["BYMONTHDAY"].split(",") if d)
            except ValueError:
                raise InvalidRecurrenceError(
                    f"BYMONTHDAY must be integers: {parts['BYMONTHDAY']!r}"
                ) from None
        interval = _int("INTERVAL")
        return cls(
            freq=freq,
            interval=1 if interval is None else interval,
            count=_int("COUNT"),
            until=until,
            byday=byday,
            bymonthday=bymonthday,
        )

    def to_rrule(self) -> str:
        """Serialize to an RRULE value (inverse of :meth:`parse`)."""
        out = [f"FREQ={self.freq.value}"]
        if self.interval != 1:
            out.append(f"INTERVAL={self.interval}")
        if self.count is not None:
            out.append(f"COUNT={self.count}")
        if self.until is not None:
            out.append(f"UNTIL={_format_until(self.until)}")
        if self.byday:
            out.append("BYDAY=" + ",".join(str(d) for d in self.byday))
        if self.bymonthday:
            out.append("BYMONTHDAY=" + ",".join(str(d) for d in self.bymonthday))
        return ";".join(out)

    __str__ = to_rrule

    # -- expansion ---------------------------------------------------------

    def iter_starts(
        self,
        dtstart: datetime,
        *,
        exdates: tuple[datetime, ...] = (),
        limit: int = 100_000,
        not_after: datetime | None = None,
    ) -> Iterator[datetime]:
        """Yield occurrence starts >= DTSTART, in order, EXDATEs removed.

        Unbounded rules yield forever unless ``not_after`` is given (no
        occurrence starting after it is yielded); ``expand`` always passes
        it. ``limit`` caps generated candidates as a runaway guard.
        """
        if not _is_aware(dtstart):
            raise InvalidRecurrenceError("DTSTART must be timezone-aware")
        excluded = {moment.astimezone(UTC) for moment in exdates}
        produced = 0  # candidates counting toward COUNT (pre-EXDATE)
        generated = 0
        for period_start in self._period_starts(dtstart.date()):
            if not_after is not None and period_start > not_after.astimezone(dtstart.tzinfo).date():
                return
            for candidate in self._candidates(dtstart, period_start):
                if candidate < dtstart:
                    continue
                if self._past_until(candidate):
                    return
                produced += 1
                generated += 1
                if generated > limit:
                    raise ExpansionLimitError(
                        f"recurrence expansion exceeded {limit} generated occurrences"
                    )
                if candidate.astimezone(UTC) not in excluded:
                    yield candidate
                if self.count is not None and produced >= self.count:
                    return

    def _past_until(self, candidate: datetime) -> bool:
        if self.until is None:
            return False
        if isinstance(self.until, datetime):
            return candidate > self.until
        return candidate.date() > self.until

    def _period_starts(self, first: date) -> Iterator[date]:
        """Anchor date of each successive period (day/week-Monday/month/year)."""
        if self.freq is Frequency.DAILY:
            current = first
            while True:
                yield current
                current += timedelta(days=self.interval)
        elif self.freq is Frequency.WEEKLY:
            current = first - timedelta(days=first.weekday())
            while True:
                yield current
                current += timedelta(weeks=self.interval)
        elif self.freq is Frequency.MONTHLY:
            year, month = first.year, first.month
            while True:
                yield date(year, month, 1)
                month += self.interval
                year += (month - 1) // 12
                month = (month - 1) % 12 + 1
        else:  # YEARLY
            year = first.year
            while True:
                yield date(year, 1, 1)
                year += self.interval

    def _candidates(self, dtstart: datetime, period: date) -> list[datetime]:
        dates = self._candidate_dates(dtstart.date(), period)
        wall = dtstart.timetz().replace(tzinfo=None)
        return sorted(datetime.combine(day, wall, tzinfo=dtstart.tzinfo) for day in dates)

    def _candidate_dates(self, start: date, period: date) -> set[date]:
        if self.freq is Frequency.DAILY:
            days = {period}
            return {d for d in days if self._matches_filters(d)}
        if self.freq is Frequency.WEEKLY:
            weekdays = {spec.weekday for spec in self.byday} or {start.weekday()}
            days = {period + timedelta(days=wd) for wd in weekdays}
            return {d for d in days if self._matches_bymonthday(d)}
        if self.freq is Frequency.MONTHLY:
            return self._month_candidates(start, period.year, period.month)
        # YEARLY
        if not self.byday and not self.bymonthday:
            try:
                return {date(period.year, start.month, start.day)}
            except ValueError:  # Feb 29 in a non-leap year
                return set()
        byday_dates: set[date] | None = None
        if self.byday:
            byday_dates = set()
            for spec in self.byday:
                byday_dates |= _weekday_dates_in_year(period.year, spec)
        monthday_dates: set[date] | None = None
        if self.bymonthday:
            monthday_dates = set()
            for month in range(1, 13):
                monthday_dates |= _monthday_dates(period.year, month, self.bymonthday)
        return _combine(byday_dates, monthday_dates)

    def _month_candidates(self, start: date, year: int, month: int) -> set[date]:
        if not self.byday and not self.bymonthday:
            return _monthday_dates(year, month, (start.day,))
        byday_dates: set[date] | None = None
        if self.byday:
            byday_dates = set()
            for spec in self.byday:
                byday_dates |= _weekday_dates_in_month(year, month, spec)
        monthday_dates = _monthday_dates(year, month, self.bymonthday) if self.bymonthday else None
        return _combine(byday_dates, monthday_dates)

    def _matches_filters(self, day: date) -> bool:
        if self.byday and day.weekday() not in {s.weekday for s in self.byday}:
            return False
        return self._matches_bymonthday(day)

    def _matches_bymonthday(self, day: date) -> bool:
        if not self.bymonthday:
            return True
        last = _calendar.monthrange(day.year, day.month)[1]
        return any(day.day == (md if md > 0 else last + md + 1) for md in self.bymonthday)


def _combine(a: set[date] | None, b: set[date] | None) -> set[date]:
    if a is None:
        return b or set()
    if b is None:
        return a
    return a & b  # both present: must match both (Friday the 13th)


def _monthday_dates(year: int, month: int, monthdays: tuple[int, ...]) -> set[date]:
    last = _calendar.monthrange(year, month)[1]
    out: set[date] = set()
    for monthday in monthdays:
        day = monthday if monthday > 0 else last + monthday + 1
        if 1 <= day <= last:
            out.add(date(year, month, day))
    return out


def _weekday_dates_in_month(year: int, month: int, spec: DaySpec) -> set[date]:
    last = _calendar.monthrange(year, month)[1]
    matches = [
        date(year, month, day)
        for day in range(1, last + 1)
        if date(year, month, day).weekday() == spec.weekday
    ]
    return _pick_ordinal(matches, spec.ordinal)


def _weekday_dates_in_year(year: int, spec: DaySpec) -> set[date]:
    first = date(year, 1, 1)
    offset = (spec.weekday - first.weekday()) % 7
    matches = []
    current = first + timedelta(days=offset)
    while current.year == year:
        matches.append(current)
        current += timedelta(weeks=1)
    return _pick_ordinal(matches, spec.ordinal)


def _pick_ordinal(matches: list[date], ordinal: int | None) -> set[date]:
    if ordinal is None:
        return set(matches)
    index = ordinal - 1 if ordinal > 0 else len(matches) + ordinal
    return {matches[index]} if 0 <= index < len(matches) else set()


def _parse_until(value: str) -> datetime | date:
    value = value.strip().upper()
    try:
        if re.fullmatch(r"\d{8}", value):
            return datetime.strptime(value, "%Y%m%d").date()
        if re.fullmatch(r"\d{8}T\d{6}Z", value):
            return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        if re.fullmatch(r"\d{8}T\d{6}", value):
            raise InvalidRecurrenceError(
                "UNTIL datetime must be UTC (…Z) when DTSTART is timezone-aware"
            )
    except ValueError:
        raise InvalidRecurrenceError(f"invalid UNTIL value: {value!r}") from None
    raise InvalidRecurrenceError(f"invalid UNTIL value: {value!r}")


def _format_until(until: datetime | date) -> str:
    if isinstance(until, datetime):
        return until.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    return until.strftime("%Y%m%d")


__all__ = ["DaySpec", "Frequency", "RecurrenceRule"]
