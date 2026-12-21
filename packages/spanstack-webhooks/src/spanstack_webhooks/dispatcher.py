"""Outbound webhook subscriptions, dispatch, retries, DLQ and delivery log.

No network here: the transport is an injected callable
``transport(url, body_bytes, headers) -> int | response`` where an int is
the HTTP status code and a response object just needs a ``status_code``
attribute. 2xx means delivered; anything else (or a raised exception) is a
failed attempt. Time is an injected ``clock() -> aware datetime``; retries
are scheduled as computed ``next_attempt_at`` times and only run when
:meth:`WebhookDispatcher.process_due` (or :meth:`flush` with an injected
sleeper) is called -- this module never sleeps on its own.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import Any
from urllib.parse import urlparse

from .errors import (
    InvalidDeliveryStateError,
    InvalidEventError,
    InvalidSubscriptionError,
    UnknownDeliveryError,
    UnknownSubscriptionError,
)
from .signing import build_headers

Transport = Callable[[str, bytes, dict[str, str]], Any]
Clock = Callable[[], datetime]
Sleeper = Callable[[float], None]


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _require_aware(value: datetime, what: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise InvalidEventError(f"{what} must be a timezone-aware datetime, got {value!r}")
    return value


def event_matches(pattern: str, event_type: str) -> bool:
    """``*`` matches all, ``order.*`` a prefix family, otherwise exact."""
    if pattern == "*":
        return True
    if pattern.endswith(".*"):
        return event_type.startswith(pattern[:-1])  # keeps the dot: "order."
    return pattern == event_type


@dataclass(frozen=True)
class RetryPolicy:
    """Exponential backoff: delay after attempt n is base * multiplier**(n-1),
    capped at ``max_delay_seconds``. Deterministic (no jitter) so schedules
    are exactly reproducible; add jitter in your transport/scheduler if
    thundering herds matter."""

    max_attempts: int = 5
    base_delay_seconds: float = 30.0
    multiplier: float = 2.0
    max_delay_seconds: float = 3600.0

    def __post_init__(self) -> None:
        if isinstance(self.max_attempts, bool) or not isinstance(self.max_attempts, int):
            raise InvalidSubscriptionError("max_attempts must be an int")
        if self.max_attempts < 1:
            raise InvalidSubscriptionError("max_attempts must be >= 1")
        if self.base_delay_seconds < 0 or self.max_delay_seconds < 0:
            raise InvalidSubscriptionError("retry delays must be >= 0")
        if self.multiplier < 1:
            raise InvalidSubscriptionError("retry multiplier must be >= 1")

    def delay_after(self, attempt_number: int) -> float:
        """Seconds to wait after failed attempt ``attempt_number`` (1-based)."""
        if attempt_number < 1:
            raise InvalidSubscriptionError("attempt_number must be >= 1")
        delay = self.base_delay_seconds * self.multiplier ** (attempt_number - 1)
        return min(delay, self.max_delay_seconds)

    def schedule(self) -> list[float]:
        """All inter-attempt delays for a delivery that keeps failing."""
        return [self.delay_after(n) for n in range(1, self.max_attempts)]


@dataclass
class Subscription:
    """One outbound endpoint. ``events`` holds exact types, ``prefix.*``
    patterns, or ``*``. ``secret`` signs every delivery; keep it out of logs
    (``repr`` hides it)."""

    url: str
    events: tuple[str, ...]
    secret: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    enabled: bool = True
    description: str = ""
    consecutive_failures: int = 0
    disabled_reason: str | None = None
    created_at: datetime | None = None

    def __post_init__(self) -> None:
        parsed = urlparse(self.url) if isinstance(self.url, str) else None
        if parsed is None or parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise InvalidSubscriptionError(f"url must be an absolute http(s) URL, got {self.url!r}")
        events = (self.events,) if isinstance(self.events, str) else tuple(self.events)
        if not events or any(not isinstance(e, str) or not e.strip() for e in events):
            raise InvalidSubscriptionError("events must be a non-empty list of event types")
        self.events = tuple(e.strip() for e in events)
        if not isinstance(self.secret, str) or not self.secret:
            raise InvalidSubscriptionError("secret must be a non-empty string")

    def __repr__(self) -> str:  # never leak the secret
        return (
            f"Subscription(id={self.id!r}, url={self.url!r}, events={self.events!r}, "
            f"enabled={self.enabled!r})"
        )

    def matches(self, event_type: str) -> bool:
        return self.enabled and any(event_matches(p, event_type) for p in self.events)


class DeliveryStatus(Enum):
    PENDING = "pending"  # created or awaiting its next retry
    DELIVERED = "delivered"
    DEAD_LETTER = "dead_letter"  # exhausted max_attempts; in the DLQ


@dataclass(frozen=True)
class DeliveryAttempt:
    attempt_number: int
    attempted_at: datetime
    response_code: int | None  # None when the transport raised
    error: str | None = None
    next_attempt_at: datetime | None = None

    @property
    def succeeded(self) -> bool:
        return self.response_code is not None and 200 <= self.response_code < 300


@dataclass
class Delivery:
    id: str
    subscription_id: str
    event_id: str
    event_type: str
    payload: dict[str, Any]
    created_at: datetime
    status: DeliveryStatus = DeliveryStatus.PENDING
    attempts: list[DeliveryAttempt] = field(default_factory=list)
    next_attempt_at: datetime | None = None
    replay_of: str | None = None

    @property
    def attempt_count(self) -> int:
        return len(self.attempts)

    @property
    def last_response_code(self) -> int | None:
        return self.attempts[-1].response_code if self.attempts else None


@dataclass(frozen=True)
class DeliveryLogEntry:
    """One flattened row of the delivery log (one per attempt)."""

    delivery_id: str
    subscription_id: str
    event_type: str
    attempt_number: int
    attempted_at: datetime
    response_code: int | None
    error: str | None
    status: DeliveryStatus


class WebhookDispatcher:
    """In-memory subscription registry + dispatcher. One process only;
    persist subscriptions/deliveries yourself if they must survive restarts.

    ``disable_after_failures``: when set, a subscription is auto-disabled
    after that many consecutive deliveries land in the DLQ (a success resets
    the counter). ``None`` (default) never auto-disables.
    """

    def __init__(
        self,
        transport: Transport,
        *,
        clock: Clock | None = None,
        retry_policy: RetryPolicy | None = None,
        disable_after_failures: int | None = None,
    ) -> None:
        if not callable(transport):
            raise InvalidSubscriptionError("transport must be callable")
        if disable_after_failures is not None and disable_after_failures < 1:
            raise InvalidSubscriptionError("disable_after_failures must be >= 1 or None")
        self._transport = transport
        self._clock = clock or _utcnow
        self.retry_policy = retry_policy or RetryPolicy()
        self.disable_after_failures = disable_after_failures
        self._subscriptions: dict[str, Subscription] = {}
        self._deliveries: dict[str, Delivery] = {}

    # -- subscriptions ----------------------------------------------------
    def subscribe(
        self,
        url: str,
        events: str | Iterable[str],
        secret: str,
        *,
        description: str = "",
    ) -> Subscription:
        sub = Subscription(
            url=url,
            events=(events,) if isinstance(events, str) else tuple(events),
            secret=secret,
            description=description,
            created_at=_require_aware(self._clock(), "clock()"),
        )
        self._subscriptions[sub.id] = sub
        return sub

    def get_subscription(self, subscription_id: str) -> Subscription:
        try:
            return self._subscriptions[subscription_id]
        except KeyError:
            raise UnknownSubscriptionError(subscription_id) from None

    def subscriptions(self) -> list[Subscription]:
        return list(self._subscriptions.values())

    def unsubscribe(self, subscription_id: str) -> Subscription:
        self.get_subscription(subscription_id)
        return self._subscriptions.pop(subscription_id)

    def disable(self, subscription_id: str, reason: str = "disabled manually") -> Subscription:
        sub = self.get_subscription(subscription_id)
        sub.enabled = False
        sub.disabled_reason = reason
        return sub

    def enable(self, subscription_id: str) -> Subscription:
        sub = self.get_subscription(subscription_id)
        sub.enabled = True
        sub.disabled_reason = None
        sub.consecutive_failures = 0
        return sub

    def matching(self, event_type: str) -> list[Subscription]:
        return [s for s in self._subscriptions.values() if s.matches(event_type)]

    # -- dispatch ---------------------------------------------------------
    def dispatch(self, event_type: str, payload: Mapping[str, Any]) -> list[Delivery]:
        """Create a delivery per matching enabled subscription and attempt
        each once, immediately. Failures are scheduled per the retry policy
        (see :meth:`process_due`); exhausted deliveries go to the DLQ."""
        if not isinstance(event_type, str) or not event_type.strip():
            raise InvalidEventError(f"event_type must be a non-empty string, got {event_type!r}")
        if not isinstance(payload, Mapping):
            raise InvalidEventError(f"payload must be a mapping, got {type(payload).__name__}")
        try:
            json.dumps(payload)
        except (TypeError, ValueError) as exc:
            raise InvalidEventError(f"payload is not JSON-serializable: {exc}") from None
        now = _require_aware(self._clock(), "clock()")
        event_id = uuid.uuid4().hex
        deliveries = []
        for sub in self.matching(event_type.strip()):
            delivery = Delivery(
                id=uuid.uuid4().hex,
                subscription_id=sub.id,
                event_id=event_id,
                event_type=event_type.strip(),
                payload=dict(payload),
                created_at=now,
            )
            self._deliveries[delivery.id] = delivery
            self._attempt(delivery, sub, now)
            deliveries.append(delivery)
        return deliveries

    def _body(self, delivery: Delivery) -> bytes:
        envelope = {
            "id": delivery.event_id,
            "type": delivery.event_type,
            "created_at": delivery.created_at.isoformat(),
            "data": delivery.payload,
        }
        return json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode("utf-8")

    def _attempt(self, delivery: Delivery, sub: Subscription, now: datetime) -> None:
        body = self._body(delivery)
        headers = build_headers(
            sub.secret,
            body,
            event_type=delivery.event_type,
            delivery_id=delivery.id,
            timestamp=int(now.timestamp()),
        )
        response_code: int | None = None
        error: str | None = None
        try:
            result = self._transport(sub.url, body, headers)
            code = result if isinstance(result, int) else getattr(result, "status_code", None)
            if isinstance(code, bool) or not isinstance(code, int):
                error = f"transport returned no usable status code: {result!r}"
            else:
                response_code = code
        except Exception as exc:  # noqa: BLE001 - transport failure = failed attempt
            error = f"{type(exc).__name__}: {exc}"
        number = delivery.attempt_count + 1
        succeeded = response_code is not None and 200 <= response_code < 300
        next_at: datetime | None = None
        if succeeded:
            delivery.status = DeliveryStatus.DELIVERED
            sub.consecutive_failures = 0
        elif number >= self.retry_policy.max_attempts:
            delivery.status = DeliveryStatus.DEAD_LETTER
            sub.consecutive_failures += 1
            if (
                self.disable_after_failures is not None
                and sub.consecutive_failures >= self.disable_after_failures
                and sub.enabled
            ):
                sub.enabled = False
                sub.disabled_reason = (
                    f"auto-disabled after {sub.consecutive_failures} "
                    "consecutive dead-lettered deliveries"
                )
        else:
            delivery.status = DeliveryStatus.PENDING
            next_at = now + timedelta(seconds=self.retry_policy.delay_after(number))
        delivery.next_attempt_at = next_at
        delivery.attempts.append(
            DeliveryAttempt(
                attempt_number=number,
                attempted_at=now,
                response_code=response_code,
                error=error,
                next_attempt_at=next_at,
            )
        )

    def process_due(self, now: datetime | None = None) -> list[Delivery]:
        """Attempt every pending delivery whose ``next_attempt_at`` is due.
        Returns the deliveries attempted. Deliveries for subscriptions that
        were removed or disabled since dispatch are skipped (still pending)."""
        moment = _require_aware(now, "now") if now is not None else self._clock()
        _require_aware(moment, "clock()")
        attempted = []
        for delivery in list(self._deliveries.values()):
            if delivery.status is not DeliveryStatus.PENDING:
                continue
            if delivery.next_attempt_at is None or delivery.next_attempt_at > moment:
                continue
            sub = self._subscriptions.get(delivery.subscription_id)
            if sub is None or not sub.enabled:
                continue
            self._attempt(delivery, sub, moment)
            attempted.append(delivery)
        return attempted

    def flush(self, sleeper: Sleeper, *, max_rounds: int = 1000) -> list[Delivery]:
        """Drive all pending deliveries to delivered/DLQ, sleeping (via the
        injected ``sleeper``) until each next attempt is due. Tests inject a
        fake sleeper that advances a fake clock -- no real sleeping."""
        if not callable(sleeper):
            raise InvalidDeliveryStateError("sleeper must be callable")
        attempted: list[Delivery] = []
        for _ in range(max_rounds):
            round_attempted = self.process_due()
            attempted.extend(round_attempted)
            pending = [
                d
                for d in self._deliveries.values()
                if d.status is DeliveryStatus.PENDING and d.next_attempt_at is not None
            ]
            if not pending:
                return attempted
            now = _require_aware(self._clock(), "clock()")
            wait = min((d.next_attempt_at - now).total_seconds() for d in pending)  # type: ignore[operator]
            if wait > 0:
                sleeper(wait)
            elif not round_attempted:
                return attempted  # due but subscription gone/disabled: cannot progress
        return attempted

    # -- log / DLQ / replay -------------------------------------------------
    def get_delivery(self, delivery_id: str) -> Delivery:
        try:
            return self._deliveries[delivery_id]
        except KeyError:
            raise UnknownDeliveryError(delivery_id) from None

    def deliveries(self, status: DeliveryStatus | None = None) -> list[Delivery]:
        rows = list(self._deliveries.values())
        return [d for d in rows if status is None or d.status is status]

    def dead_letters(self) -> list[Delivery]:
        return self.deliveries(DeliveryStatus.DEAD_LETTER)

    def delivery_log(self) -> list[DeliveryLogEntry]:
        """Flattened attempt log, in the order attempts were recorded."""
        entries = []
        for delivery in self._deliveries.values():
            for attempt in delivery.attempts:
                entries.append(
                    DeliveryLogEntry(
                        delivery_id=delivery.id,
                        subscription_id=delivery.subscription_id,
                        event_type=delivery.event_type,
                        attempt_number=attempt.attempt_number,
                        attempted_at=attempt.attempted_at,
                        response_code=attempt.response_code,
                        error=attempt.error,
                        status=delivery.status,
                    )
                )
        entries.sort(key=lambda e: (e.attempted_at, e.delivery_id, e.attempt_number))
        return entries

    def replay(self, delivery_id: str) -> Delivery:
        """Re-send a dead-lettered delivery as a fresh delivery (new id,
        ``replay_of`` set, attempt count reset) and attempt it immediately.
        The original stays in the DLQ as the audit record."""
        original = self.get_delivery(delivery_id)
        if original.status is not DeliveryStatus.DEAD_LETTER:
            raise InvalidDeliveryStateError(
                f"only dead-lettered deliveries can be replayed, this one is "
                f"{original.status.value}"
            )
        sub = self.get_subscription(original.subscription_id)
        now = _require_aware(self._clock(), "clock()")
        delivery = Delivery(
            id=uuid.uuid4().hex,
            subscription_id=sub.id,
            event_id=original.event_id,
            event_type=original.event_type,
            payload=dict(original.payload),
            created_at=now,
            replay_of=original.id,
        )
        self._deliveries[delivery.id] = delivery
        self._attempt(delivery, sub, now)
        return delivery
