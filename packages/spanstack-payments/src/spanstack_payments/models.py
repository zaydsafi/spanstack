"""Payment domain models. Amounts are integer minor units (cents) plus an
ISO currency code — deliberately independent of spanstack-money."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from .errors import InvalidRequestError


def validate_amount(amount: int, *, allow_zero: bool = False) -> int:
    if isinstance(amount, bool) or not isinstance(amount, int):
        raise InvalidRequestError("amount must be an int of minor units (e.g. cents)")
    if amount < 0 or (amount == 0 and not allow_zero):
        raise InvalidRequestError(
            "amount must be positive" if not allow_zero else "amount must be non-negative"
        )
    return amount


def validate_currency(currency: str) -> str:
    code = (currency or "").strip().lower()
    if len(code) != 3 or not code.isalpha():
        raise InvalidRequestError(f"currency must be a 3-letter code, got {currency!r}")
    return code


def _now() -> int:
    return int(time.time())


class CheckoutStatus(StrEnum):
    OPEN = "open"
    COMPLETE = "complete"
    EXPIRED = "expired"


class SubscriptionStatus(StrEnum):
    TRIALING = "trialing"
    ACTIVE = "active"
    PAST_DUE = "past_due"
    CANCELED = "canceled"
    INCOMPLETE = "incomplete"


class InvoiceStatus(StrEnum):
    DRAFT = "draft"
    OPEN = "open"
    PAID = "paid"
    VOID = "void"
    UNCOLLECTIBLE = "uncollectible"


class RefundStatus(StrEnum):
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELED = "canceled"


@dataclass
class LineItem:
    name: str
    amount: int  # minor units, per unit
    currency: str = "usd"
    quantity: int = 1

    def __post_init__(self) -> None:
        if not self.name:
            raise InvalidRequestError("line item needs a name")
        validate_amount(self.amount, allow_zero=True)
        self.currency = validate_currency(self.currency)
        if (
            isinstance(self.quantity, bool)
            or not isinstance(self.quantity, int)
            or self.quantity < 1
        ):
            raise InvalidRequestError("quantity must be a positive int")

    @property
    def total(self) -> int:
        return self.amount * self.quantity


@dataclass
class Customer:
    id: str
    email: str | None = None
    name: str | None = None
    metadata: dict[str, str] = field(default_factory=dict)
    created: int = field(default_factory=_now)


@dataclass
class CheckoutSession:
    id: str
    status: CheckoutStatus = CheckoutStatus.OPEN
    mode: str = "payment"  # payment | subscription | setup
    currency: str = "usd"
    amount_total: int = 0
    success_url: str = ""
    cancel_url: str = ""
    customer_id: str | None = None
    customer_email: str | None = None
    line_items: list[LineItem] = field(default_factory=list)
    payment_status: str = "unpaid"  # unpaid | paid | no_payment_required
    url: str | None = None
    expires_at: int | None = None
    metadata: dict[str, str] = field(default_factory=dict)
    created: int = field(default_factory=_now)

    @property
    def is_open(self) -> bool:
        return self.status is CheckoutStatus.OPEN


@dataclass
class Plan:
    id: str
    name: str
    amount: int
    currency: str = "usd"
    interval: str = "month"  # day | week | month | year
    interval_count: int = 1
    trial_days: int = 0

    def __post_init__(self) -> None:
        validate_amount(self.amount, allow_zero=True)
        self.currency = validate_currency(self.currency)
        if self.interval not in {"day", "week", "month", "year"}:
            raise InvalidRequestError(f"bad interval {self.interval!r}")
        if self.interval_count < 1 or self.trial_days < 0:
            raise InvalidRequestError("interval_count >= 1 and trial_days >= 0 required")


@dataclass
class Subscription:
    id: str
    customer_id: str
    plan_id: str
    status: SubscriptionStatus = SubscriptionStatus.ACTIVE
    current_period_start: int = field(default_factory=_now)
    current_period_end: int = 0
    trial_end: int | None = None
    cancel_at_period_end: bool = False
    canceled_at: int | None = None
    metadata: dict[str, str] = field(default_factory=dict)
    created: int = field(default_factory=_now)


@dataclass
class Invoice:
    id: str
    customer_id: str
    amount_due: int
    currency: str = "usd"
    status: InvoiceStatus = InvoiceStatus.DRAFT
    subscription_id: str | None = None
    amount_paid: int = 0
    hosted_invoice_url: str | None = None
    metadata: dict[str, str] = field(default_factory=dict)
    created: int = field(default_factory=_now)

    @property
    def amount_remaining(self) -> int:
        return max(0, self.amount_due - self.amount_paid)


@dataclass
class Refund:
    id: str
    amount: int
    currency: str = "usd"
    status: RefundStatus = RefundStatus.PENDING
    payment_intent_id: str | None = None
    charge_id: str | None = None
    reason: str | None = None  # duplicate | fraudulent | requested_by_customer
    metadata: dict[str, str] = field(default_factory=dict)
    created: int = field(default_factory=_now)


@dataclass
class Event:
    """A webhook event (Stripe-shaped: id, type, data.object)."""

    id: str
    type: str
    data: dict[str, Any] = field(default_factory=dict)
    created: int = field(default_factory=_now)
    livemode: bool = False

    @property
    def object(self) -> dict[str, Any]:
        obj = self.data.get("object")
        return obj if isinstance(obj, dict) else {}

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> Event:
        if not isinstance(payload, dict) or not payload.get("id") or not payload.get("type"):
            raise InvalidRequestError("event payload needs id and type")
        return cls(
            id=str(payload["id"]),
            type=str(payload["type"]),
            data=payload.get("data") or {},
            created=int(payload.get("created") or _now()),
            livemode=bool(payload.get("livemode", False)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "object": "event",
            "type": self.type,
            "data": self.data,
            "created": self.created,
            "livemode": self.livemode,
        }
