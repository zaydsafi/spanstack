"""Funnels, retention cohorts and dashboard aggregates over event lists.

All functions are pure: they take any iterable of :class:`Event` (typically
``store.query(...)``) and compute in memory. That keeps them store-agnostic
and trivially testable; for very large datasets, narrow the query range
first.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal
from urllib.parse import urlparse

from .errors import InvalidEventError
from .events import Event, ensure_utc
from .sessions import DEFAULT_SESSION_TIMEOUT, sessionize

Period = Literal["day", "week", "month"]
Bucket = Literal["hour", "day", "week", "month"]


# --------------------------------------------------------------------------
# Funnels
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class FunnelStep:
    """One funnel step: an event name, optionally restricted to a path."""

    name: str
    path: str | None = None

    def matches(self, event: Event) -> bool:
        return event.name == self.name and (self.path is None or event.path == self.path)

    @property
    def label(self) -> str:
        return self.name if self.path is None else f"{self.name}:{self.path}"


@dataclass(frozen=True)
class FunnelStepResult:
    step: FunnelStep
    visitors: int
    conversion_from_start: float
    conversion_from_previous: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "step": self.step.label,
            "visitors": self.visitors,
            "conversion_from_start": self.conversion_from_start,
            "conversion_from_previous": self.conversion_from_previous,
        }


@dataclass(frozen=True)
class FunnelResult:
    steps: tuple[FunnelStepResult, ...]

    @property
    def overall_conversion(self) -> float:
        return self.steps[-1].conversion_from_start if self.steps else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "steps": [step.to_dict() for step in self.steps],
            "overall_conversion": self.overall_conversion,
        }


def funnel(events: Iterable[Event], steps: Sequence[str | FunnelStep]) -> FunnelResult:
    """Ordered-step funnel conversion, counted per visitor.

    A visitor reaches step *k* when their events contain steps ``0..k`` in
    chronological order (other events in between are fine; repeats of an
    earlier step do not skip ahead). Steps may be plain event names or
    :class:`FunnelStep` with a path restriction, e.g. ``pageview`` on
    ``/pricing``.
    """
    if not steps:
        raise InvalidEventError("a funnel needs at least one step")
    normalized = tuple(
        step if isinstance(step, FunnelStep) else FunnelStep(str(step)) for step in steps
    )
    by_visitor: dict[str, list[Event]] = defaultdict(list)
    for event in events:
        by_visitor[event.visitor_id].append(event)

    reached = [0] * len(normalized)
    for visitor_events in by_visitor.values():
        ordered = sorted(visitor_events, key=lambda event: event.timestamp)
        depth = 0
        for event in ordered:
            if depth < len(normalized) and normalized[depth].matches(event):
                depth += 1
        for index in range(depth):
            reached[index] += 1

    results: list[FunnelStepResult] = []
    for index, step in enumerate(normalized):
        from_start = reached[index] / reached[0] if reached[0] else 0.0
        previous = reached[index - 1] if index else reached[index]
        from_previous = reached[index] / previous if previous else 0.0
        results.append(FunnelStepResult(step, reached[index], from_start, from_previous))
    return FunnelResult(tuple(results))


# --------------------------------------------------------------------------
# Retention cohorts
# --------------------------------------------------------------------------


def period_start(moment: datetime, period: Period) -> date:
    """Start date of the day/week(Monday)/month containing ``moment`` (UTC)."""
    day = ensure_utc(moment).date()
    if period == "day":
        return day
    if period == "week":
        return day - timedelta(days=day.weekday())
    if period == "month":
        return day.replace(day=1)
    raise InvalidEventError(f"unknown period: {period!r}")


def _add_periods(start: date, period: Period, count: int) -> date:
    if period == "day":
        return start + timedelta(days=count)
    if period == "week":
        return start + timedelta(weeks=count)
    month_index = start.year * 12 + (start.month - 1) + count
    return date(month_index // 12, month_index % 12 + 1, 1)


def _period_offset(cohort: date, active: date, period: Period) -> int:
    if period == "day":
        return (active - cohort).days
    if period == "week":
        return (active - cohort).days // 7
    return (active.year - cohort.year) * 12 + (active.month - cohort.month)


@dataclass(frozen=True)
class CohortResult:
    """One cohort: visitors first seen in ``cohort_start``'s period."""

    cohort_start: date
    size: int
    retained: tuple[int, ...]  # retained[offset] active in cohort period + offset

    @property
    def retention_rates(self) -> tuple[float, ...]:
        return tuple(count / self.size if self.size else 0.0 for count in self.retained)

    def to_dict(self) -> dict[str, Any]:
        return {
            "cohort_start": self.cohort_start.isoformat(),
            "size": self.size,
            "retained": list(self.retained),
            "retention_rates": list(self.retention_rates),
        }


def retention_cohorts(
    events: Iterable[Event], *, period: Period = "week", max_offset: int | None = None
) -> list[CohortResult]:
    """Cohorts by first-seen period, with activity in each later period.

    ``retained[0]`` always equals the cohort size. When ``max_offset`` is
    given, every cohort reports exactly ``max_offset + 1`` entries (zeros
    beyond observed activity); otherwise each cohort extends to its last
    observed active period. Note a cohort is only as complete as the event
    window supplied: first-seen means first seen *in this data*.
    """
    if max_offset is not None and max_offset < 0:
        raise InvalidEventError("max_offset must be >= 0")
    first_seen: dict[str, date] = {}
    active_periods: dict[str, set[date]] = defaultdict(set)
    for event in events:
        start = period_start(event.timestamp, period)
        active_periods[event.visitor_id].add(start)
        if event.visitor_id not in first_seen or start < first_seen[event.visitor_id]:
            first_seen[event.visitor_id] = start

    members: dict[date, list[str]] = defaultdict(list)
    for visitor_id, cohort in first_seen.items():
        members[cohort].append(visitor_id)

    results: list[CohortResult] = []
    for cohort in sorted(members):
        visitors = members[cohort]
        offsets: Counter[int] = Counter()
        for visitor_id in visitors:
            for active in active_periods[visitor_id]:
                offsets[_period_offset(cohort, active, period)] += 1
        length = (max_offset + 1) if max_offset is not None else (max(offsets) + 1)
        retained = tuple(offsets.get(offset, 0) for offset in range(length))
        results.append(CohortResult(cohort, len(visitors), retained))
    return results


# --------------------------------------------------------------------------
# Dashboard aggregates
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class CountedItem:
    key: str
    count: int

    def to_dict(self) -> dict[str, Any]:
        return {"key": self.key, "count": self.count}


@dataclass(frozen=True)
class TimeBucket:
    start: datetime
    events: int
    pageviews: int
    visitors: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": self.start.isoformat(),
            "events": self.events,
            "pageviews": self.pageviews,
            "visitors": self.visitors,
        }


@dataclass(frozen=True)
class Dashboard:
    total_events: int
    pageviews: int
    custom_events: int
    unique_visitors: int
    sessions: int
    bounce_rate: float
    top_pages: tuple[CountedItem, ...]
    top_referrers: tuple[CountedItem, ...]
    top_events: tuple[CountedItem, ...]
    top_sources: tuple[CountedItem, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_events": self.total_events,
            "pageviews": self.pageviews,
            "custom_events": self.custom_events,
            "unique_visitors": self.unique_visitors,
            "sessions": self.sessions,
            "bounce_rate": self.bounce_rate,
            "top_pages": [item.to_dict() for item in self.top_pages],
            "top_referrers": [item.to_dict() for item in self.top_referrers],
            "top_events": [item.to_dict() for item in self.top_events],
            "top_sources": [item.to_dict() for item in self.top_sources],
        }


def _top(counter: Counter[str], limit: int) -> tuple[CountedItem, ...]:
    ranked = sorted(counter.items(), key=lambda item: (-item[1], item[0]))
    return tuple(CountedItem(key, count) for key, count in ranked[:limit])


def _referrer_host(referrer: str) -> str:
    host = urlparse(referrer).netloc
    return host or referrer


def dashboard(
    events: Iterable[Event],
    *,
    top_limit: int = 10,
    session_timeout: timedelta | float = DEFAULT_SESSION_TIMEOUT,
) -> Dashboard:
    """Headline counts plus top pages/referrers/events/UTM sources.

    Referrers are grouped by host. Sessions and bounce rate are recomputed
    from timestamps via :func:`sessionize`.
    """
    if top_limit <= 0:
        raise InvalidEventError("top_limit must be positive")
    materialized = list(events)
    pageviews = sum(1 for event in materialized if event.is_pageview)
    sessions = sessionize(materialized, timeout=session_timeout) if materialized else []
    bounces = sum(1 for session in sessions if session.is_bounce)
    return Dashboard(
        total_events=len(materialized),
        pageviews=pageviews,
        custom_events=len(materialized) - pageviews,
        unique_visitors=len({event.visitor_id for event in materialized}),
        sessions=len(sessions),
        bounce_rate=bounces / len(sessions) if sessions else 0.0,
        top_pages=_top(
            Counter(e.path for e in materialized if e.is_pageview and e.path), top_limit
        ),
        top_referrers=_top(
            Counter(_referrer_host(e.referrer) for e in materialized if e.referrer), top_limit
        ),
        top_events=_top(Counter(e.name for e in materialized if not e.is_pageview), top_limit),
        top_sources=_top(
            Counter(e.utm.source for e in materialized if e.utm and e.utm.source), top_limit
        ),
    )


def _bucket_start(moment: datetime, bucket: Bucket) -> datetime:
    moment = ensure_utc(moment)
    if bucket == "hour":
        return moment.replace(minute=0, second=0, microsecond=0)
    day = period_start(moment, bucket)  # day/week/month share period logic
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


def _next_bucket(start: datetime, bucket: Bucket) -> datetime:
    if bucket == "hour":
        return start + timedelta(hours=1)
    day = _add_periods(start.date(), bucket, 1)
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


def timeseries(
    events: Iterable[Event],
    *,
    bucket: Bucket = "day",
    start: datetime | None = None,
    end: datetime | None = None,
) -> list[TimeBucket]:
    """Zero-filled event/pageview/visitor counts per time bucket (UTC).

    The range is ``[start, end)`` when given (events outside are ignored),
    otherwise it spans the first to the last event. Empty input with no
    explicit range returns ``[]``.
    """
    if bucket not in ("hour", "day", "week", "month"):
        raise InvalidEventError(f"unknown bucket: {bucket!r}")
    materialized = [
        event
        for event in events
        if (start is None or event.timestamp >= ensure_utc(start))
        and (end is None or event.timestamp < ensure_utc(end))
    ]
    if start is not None and end is not None and ensure_utc(end) <= ensure_utc(start):
        raise InvalidEventError("end must be after start")
    if not materialized and (start is None or end is None):
        return []

    first = _bucket_start(
        ensure_utc(start) if start else min(e.timestamp for e in materialized), bucket
    )
    if end is not None:
        last = _bucket_start(ensure_utc(end) - timedelta(microseconds=1), bucket)
    else:
        last = _bucket_start(max(e.timestamp for e in materialized), bucket)

    counts: dict[datetime, list[Event]] = defaultdict(list)
    for event in materialized:
        counts[_bucket_start(event.timestamp, bucket)].append(event)

    result: list[TimeBucket] = []
    cursor = first
    while cursor <= last:
        bucket_events = counts.get(cursor, [])
        result.append(
            TimeBucket(
                start=cursor,
                events=len(bucket_events),
                pageviews=sum(1 for e in bucket_events if e.is_pageview),
                visitors=len({e.visitor_id for e in bucket_events}),
            )
        )
        cursor = _next_bucket(cursor, bucket)
    return result
