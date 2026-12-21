"""In-memory memberships domain core: plans, subscriptions, dunning, MRR.

Global-first: no locale, timezone or currency defaults. Every datetime must
be timezone-aware, every plan names its currency explicitly (3-letter code),
money is ``Decimal`` (floats are rejected), and MRR is grouped per currency —
never summed across. Periods use calendar arithmetic (a monthly period
starting Jan 31 ends Feb 28/29, clamped), not fixed 30-day spans.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from enum import StrEnum

from .errors import DuplicateError, InvalidTransitionError, NotFoundError, ValidationError

_CURRENCY_RE = re.compile(r"^[A-Za-z]{3}$")
_LIVE = ("trialing", "active", "past_due")


def _require_aware(value: datetime, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValidationError(f"{name} must be a timezone-aware datetime")
    return value


def _decimal(value: Decimal | int | str, name: str, *, positive: bool = False) -> Decimal:
    if isinstance(value, (float, bool)):
        raise ValidationError(f"{name} must be Decimal/int/str, not float")
    try:
        amount = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValidationError(f"invalid {name}: {value!r}") from exc
    if not amount.is_finite() or amount < 0 or (positive and amount == 0):
        raise ValidationError(f"{name} must be {'positive' if positive else 'non-negative'}")
    return amount


def _currency(value: str) -> str:
    if not value or not _CURRENCY_RE.match(str(value).strip()):
        raise ValidationError("currency must be an explicit 3-letter code")
    return str(value).strip().upper()


def _clean_entitlements(items: Iterable[str] | None) -> frozenset[str]:
    return frozenset(str(i).strip().lower() for i in (items or ()) if str(i).strip())


def add_months(value: datetime, months: int) -> datetime:
    """Add calendar months, clamping the day to the target month's length."""
    total = value.year * 12 + (value.month - 1) + months
    year, month = divmod(total, 12)
    day = min(value.day, calendar.monthrange(year, month + 1)[1])
    return value.replace(year=year, month=month + 1, day=day)


class BillingInterval(StrEnum):
    MONTHLY = "monthly"
    YEARLY = "yearly"

    @property
    def months(self) -> int:
        return 1 if self is BillingInterval.MONTHLY else 12


class SubscriptionStatus(StrEnum):
    TRIALING = "trialing"
    ACTIVE = "active"
    PAST_DUE = "past_due"
    CANCELED = "canceled"
    EXPIRED = "expired"


@dataclass
class Plan:
    id: str
    name: str
    price: Decimal
    currency: str
    interval: BillingInterval
    trial_days: int = 0
    entitlements: frozenset[str] = frozenset()
    active: bool = True  # inactive plans reject new subscriptions


@dataclass
class SubscriptionEvent:
    at: datetime
    kind: str  # subscribed|trial_converted|renewed|cancel_scheduled|canceled|
    #            expired|plan_changed|payment_failed|payment_succeeded|dunning_retry
    detail: str = ""


@dataclass
class Subscription:
    id: str
    customer_id: str
    plan_id: str
    status: SubscriptionStatus
    current_period_start: datetime
    current_period_end: datetime
    created_at: datetime
    trial_end: datetime | None = None
    cancel_at_period_end: bool = False
    canceled_at: datetime | None = None
    dunning_started_at: datetime | None = None
    dunning_attempts: int = 0
    next_retry_at: datetime | None = None
    grace_end: datetime | None = None
    history: list[SubscriptionEvent] = field(default_factory=list)

    @property
    def is_live(self) -> bool:
        return self.status.value in _LIVE


@dataclass(frozen=True)
class Renewal:
    """A charge the host should collect (trial conversion or period renewal)."""

    id: str
    subscription_id: str
    customer_id: str
    plan_id: str
    amount: Decimal
    currency: str
    period_start: datetime
    period_end: datetime
    due_at: datetime
    kind: str  # trial_conversion | renewal


@dataclass(frozen=True)
class Proration:
    """Exact-Decimal plan-change math. ``net_due`` < 0 means credit owed back."""

    subscription_id: str
    old_plan_id: str
    new_plan_id: str
    currency: str
    credit: Decimal  # unused portion of the old plan
    debit: Decimal  # owed for the new plan (prorated or full, see change_plan)
    net_due: Decimal
    effective_at: datetime
    new_period_end: datetime


@dataclass(frozen=True)
class DunningAction:
    subscription_id: str
    kind: str  # retry | canceled
    attempt: int
    at: datetime


@dataclass(frozen=True)
class DunningPolicy:
    """Retry offsets (days after the first failure) and the grace window.

    After the last retry the subscription stays ``past_due`` until
    ``grace_end`` (= failure + ``grace_days``), then it is canceled.
    """

    retry_offsets_days: tuple[int, ...] = (1, 3, 7)
    grace_days: int = 14

    def __post_init__(self) -> None:
        offsets = tuple(self.retry_offsets_days)
        if any(isinstance(o, bool) or not isinstance(o, int) or o < 0 for o in offsets):
            raise ValidationError("retry_offsets_days must be non-negative ints")
        if list(offsets) != sorted(set(offsets)):
            raise ValidationError("retry_offsets_days must be strictly increasing")
        if isinstance(self.grace_days, bool) or not isinstance(self.grace_days, int):
            raise ValidationError("grace_days must be an int")
        if self.grace_days < 0 or (offsets and self.grace_days < offsets[-1]):
            raise ValidationError("grace_days must cover the last retry offset")


class Memberships:
    """Plans + subscriptions. ``clock`` is injected for testability."""

    def __init__(
        self,
        *,
        clock: Callable[[], datetime] | None = None,
        dunning: DunningPolicy | None = None,
    ) -> None:
        self._clock = clock or (lambda: datetime.now(UTC))
        self.dunning = dunning or DunningPolicy()
        self._plans: dict[str, Plan] = {}
        self._subs: dict[str, Subscription] = {}
        self._renewals: list[Renewal] = []
        self._seq = {"plan": 0, "subscription": 0, "renewal": 0}

    def _now(self, now: datetime | None) -> datetime:
        return _require_aware(now if now is not None else self._clock(), "now")

    def _next_id(self, kind: str) -> str:
        self._seq[kind] += 1
        return f"{kind}-{self._seq[kind]}"

    # -- plans ------------------------------------------------------------
    def add_plan(
        self,
        name: str,
        price: Decimal | int | str,
        currency: str,
        interval: BillingInterval | str = BillingInterval.MONTHLY,
        *,
        trial_days: int = 0,
        entitlements: Iterable[str] | None = None,
        plan_id: str | None = None,
    ) -> Plan:
        if not str(name).strip():
            raise ValidationError("plan name must not be blank")
        try:
            interval = BillingInterval(str(interval).lower())
        except ValueError as exc:
            raise ValidationError(f"interval must be monthly/yearly: {interval!r}") from exc
        if isinstance(trial_days, bool) or not isinstance(trial_days, int) or trial_days < 0:
            raise ValidationError("trial_days must be a non-negative int")
        pid = str(plan_id).strip() if plan_id else self._next_id("plan")
        if not pid:
            raise ValidationError("plan_id must not be blank")
        if pid in self._plans:
            raise DuplicateError(f"plan already exists: {pid}")
        plan = Plan(
            id=pid,
            name=str(name).strip(),
            price=_decimal(price, "price"),
            currency=_currency(currency),
            interval=interval,
            trial_days=trial_days,
            entitlements=_clean_entitlements(entitlements),
        )
        self._plans[pid] = plan
        return plan

    def get_plan(self, plan_id: str) -> Plan:
        try:
            return self._plans[plan_id]
        except KeyError as exc:
            raise NotFoundError(f"unknown plan: {plan_id}") from exc

    def list_plans(self, *, active_only: bool = False) -> list[Plan]:
        return [p for p in self._plans.values() if p.active or not active_only]

    def deactivate_plan(self, plan_id: str) -> Plan:
        plan = self.get_plan(plan_id)
        plan.active = False
        return plan

    # -- subscriptions ------------------------------------------------------
    def get_subscription(self, subscription_id: str) -> Subscription:
        try:
            return self._subs[subscription_id]
        except KeyError as exc:
            raise NotFoundError(f"unknown subscription: {subscription_id}") from exc

    def subscriptions_for(self, customer_id: str) -> list[Subscription]:
        return [s for s in self._subs.values() if s.customer_id == customer_id]

    def subscribe(
        self,
        customer_id: str,
        plan_id: str,
        *,
        start: datetime | None = None,
        trial_days: int | None = None,
    ) -> Subscription:
        """Start a subscription; with a trial it begins ``trialing`` (no charge)."""
        if not str(customer_id).strip():
            raise ValidationError("customer_id must not be blank")
        plan = self.get_plan(plan_id)
        if not plan.active:
            raise InvalidTransitionError(f"plan is not accepting subscriptions: {plan_id}")
        customer_id = str(customer_id).strip()
        for sub in self._subs.values():
            if sub.customer_id == customer_id and sub.plan_id == plan_id and sub.is_live:
                raise DuplicateError(f"{customer_id} already has a live {plan_id} subscription")
        begin = self._now(start)
        trial = plan.trial_days if trial_days is None else trial_days
        if isinstance(trial, bool) or not isinstance(trial, int) or trial < 0:
            raise ValidationError("trial_days must be a non-negative int")
        if trial:
            status, period_end, trial_end = (
                SubscriptionStatus.TRIALING,
                begin + timedelta(days=trial),
                begin + timedelta(days=trial),
            )
        else:
            status = SubscriptionStatus.ACTIVE
            period_end, trial_end = add_months(begin, plan.interval.months), None
        sub = Subscription(
            id=self._next_id("subscription"),
            customer_id=customer_id,
            plan_id=plan_id,
            status=status,
            current_period_start=begin,
            current_period_end=period_end,
            created_at=begin,
            trial_end=trial_end,
        )
        sub.history.append(SubscriptionEvent(begin, "subscribed", plan_id))
        self._subs[sub.id] = sub
        return sub

    def cancel(
        self, subscription_id: str, *, immediate: bool = False, now: datetime | None = None
    ) -> Subscription:
        """Cancel now, or schedule it: access runs to period end, then ``expired``."""
        sub = self.get_subscription(subscription_id)
        at = self._now(now)
        if not sub.is_live:
            raise InvalidTransitionError(f"cannot cancel a {sub.status.value} subscription")
        if immediate:
            sub.status = SubscriptionStatus.CANCELED
            sub.canceled_at = at
            sub.cancel_at_period_end = False
            sub.next_retry_at = None
            sub.history.append(SubscriptionEvent(at, "canceled", "immediate"))
        else:
            sub.cancel_at_period_end = True
            sub.history.append(SubscriptionEvent(at, "cancel_scheduled", "at period end"))
        return sub

    def resume(self, subscription_id: str, *, now: datetime | None = None) -> Subscription:
        """Undo a scheduled cancel while the subscription is still live."""
        sub = self.get_subscription(subscription_id)
        if not sub.is_live or not sub.cancel_at_period_end:
            raise InvalidTransitionError("only a live subscription with a scheduled cancel resumes")
        sub.cancel_at_period_end = False
        sub.history.append(SubscriptionEvent(self._now(now), "resumed", "cancel undone"))
        return sub

    def change_plan(
        self, subscription_id: str, new_plan_id: str, *, now: datetime | None = None
    ) -> Proration:
        """Switch plans with Decimal proration (no float, no minor-unit rounding).

        Same interval: the period end is kept; credit = unused old price,
        debit = new price for the remaining fraction of the period.
        Different interval: a fresh period starts now; credit is still the
        unused old price, debit is the full new price. Trialing subscriptions
        switch free (credit/debit zero) and keep their trial end. Currencies
        must match — there is no FX here. A negative ``net_due`` is credit
        the host owes the customer; nothing is charged by this package.
        """
        sub = self.get_subscription(subscription_id)
        new_plan = self.get_plan(new_plan_id)
        at = self._now(now)
        if not sub.is_live or sub.status is SubscriptionStatus.PAST_DUE:
            raise InvalidTransitionError(f"cannot change plan while {sub.status.value}")
        if new_plan_id == sub.plan_id:
            raise ValidationError("new plan is the current plan")
        if not new_plan.active:
            raise InvalidTransitionError(f"plan is not accepting subscriptions: {new_plan_id}")
        old_plan = self.get_plan(sub.plan_id)
        if new_plan.currency != old_plan.currency:
            raise ValidationError("plan change across currencies needs host-side FX")
        for other in self._subs.values():
            if (
                other.id != sub.id
                and other.customer_id == sub.customer_id
                and other.plan_id == new_plan_id
                and other.is_live
            ):
                raise DuplicateError(f"{sub.customer_id} already has a live {new_plan_id}")
        if sub.status is SubscriptionStatus.TRIALING:
            credit = debit = Decimal(0)
            new_end = sub.current_period_end
        else:
            total = Decimal(
                int((sub.current_period_end - sub.current_period_start).total_seconds())
            )
            remaining = Decimal(int((sub.current_period_end - at).total_seconds()))
            if total <= 0 or remaining < 0:
                raise InvalidTransitionError("current period has already ended; advance() first")
            fraction = remaining / total
            credit = old_plan.price * fraction
            if new_plan.interval is old_plan.interval:
                debit, new_end = new_plan.price * fraction, sub.current_period_end
            else:
                debit = new_plan.price
                sub.current_period_start = at
                new_end = add_months(at, new_plan.interval.months)
        sub.plan_id = new_plan_id
        sub.current_period_end = new_end
        sub.history.append(SubscriptionEvent(at, "plan_changed", f"{old_plan.id}->{new_plan_id}"))
        return Proration(
            subscription_id=sub.id,
            old_plan_id=old_plan.id,
            new_plan_id=new_plan_id,
            currency=new_plan.currency,
            credit=credit,
            debit=debit,
            net_due=debit - credit,
            effective_at=at,
            new_period_end=new_end,
        )

    # -- renewals / lifecycle sweep ----------------------------------------
    def _charge(self, sub: Subscription, plan: Plan, start: datetime, kind: str) -> Renewal:
        end = add_months(start, plan.interval.months)
        renewal = Renewal(
            id=self._next_id("renewal"),
            subscription_id=sub.id,
            customer_id=sub.customer_id,
            plan_id=plan.id,
            amount=plan.price,
            currency=plan.currency,
            period_start=start,
            period_end=end,
            due_at=start,
            kind=kind,
        )
        self._renewals.append(renewal)
        sub.current_period_start, sub.current_period_end = start, end
        return renewal

    def advance(self, now: datetime | None = None) -> list[Renewal]:
        """Sweep time forward; returns the charges generated by this call.

        Trial end converts to ``active`` with a charge (or expires if a cancel
        was scheduled). Active periods that have ended renew — catching up
        period by period, one charge each — or expire if cancel was
        scheduled. ``past_due`` subscriptions are left to dunning.
        """
        at = self._now(now)
        generated: list[Renewal] = []
        for sub in self._subs.values():
            plan = self.get_plan(sub.plan_id)
            while sub.is_live and sub.status is not SubscriptionStatus.PAST_DUE:
                if sub.current_period_end > at:
                    break
                boundary = sub.current_period_end
                if sub.cancel_at_period_end:
                    sub.status = SubscriptionStatus.EXPIRED
                    sub.canceled_at = boundary
                    sub.history.append(SubscriptionEvent(boundary, "expired", "period ended"))
                    break
                if sub.status is SubscriptionStatus.TRIALING:
                    sub.status = SubscriptionStatus.ACTIVE
                    sub.trial_end = None
                    generated.append(self._charge(sub, plan, boundary, "trial_conversion"))
                    sub.history.append(SubscriptionEvent(boundary, "trial_converted", plan.id))
                else:
                    generated.append(self._charge(sub, plan, boundary, "renewal"))
                    sub.history.append(SubscriptionEvent(boundary, "renewed", plan.id))
        return generated

    # Backwards-friendly alias: generating renewals is the same sweep.
    generate_renewals = advance

    def renewals(self, subscription_id: str | None = None) -> list[Renewal]:
        if subscription_id is None:
            return list(self._renewals)
        self.get_subscription(subscription_id)
        return [r for r in self._renewals if r.subscription_id == subscription_id]

    # -- dunning -------------------------------------------------------------
    def mark_payment_failed(
        self, subscription_id: str, *, now: datetime | None = None
    ) -> Subscription:
        """Enter ``past_due`` and schedule retries + grace from the policy."""
        sub = self.get_subscription(subscription_id)
        at = self._now(now)
        if sub.status not in (SubscriptionStatus.ACTIVE, SubscriptionStatus.TRIALING):
            raise InvalidTransitionError(f"payment cannot fail while {sub.status.value}")
        sub.status = SubscriptionStatus.PAST_DUE
        sub.dunning_started_at = at
        sub.dunning_attempts = 0
        offsets = self.dunning.retry_offsets_days
        sub.next_retry_at = at + timedelta(days=offsets[0]) if offsets else None
        sub.grace_end = at + timedelta(days=self.dunning.grace_days)
        sub.history.append(SubscriptionEvent(at, "payment_failed", "dunning started"))
        return sub

    def mark_payment_succeeded(
        self, subscription_id: str, *, now: datetime | None = None
    ) -> Subscription:
        """Clear dunning back to ``active`` (call ``advance`` to catch up periods)."""
        sub = self.get_subscription(subscription_id)
        at = self._now(now)
        if sub.status is not SubscriptionStatus.PAST_DUE:
            raise InvalidTransitionError(f"no failed payment to recover while {sub.status.value}")
        sub.status = SubscriptionStatus.ACTIVE
        sub.dunning_started_at = sub.next_retry_at = sub.grace_end = None
        sub.dunning_attempts = 0
        sub.history.append(SubscriptionEvent(at, "payment_succeeded", "dunning cleared"))
        return sub

    def process_dunning(self, now: datetime | None = None) -> list[DunningAction]:
        """Emit due retries; cancel subscriptions whose grace window has ended.

        The host performs the actual charge attempt for each ``retry`` action
        and reports the outcome via ``mark_payment_succeeded``/``_failed``.
        """
        at = self._now(now)
        actions: list[DunningAction] = []
        for sub in self._subs.values():
            if sub.status is not SubscriptionStatus.PAST_DUE:
                continue
            if sub.grace_end is not None and at >= sub.grace_end:
                sub.status = SubscriptionStatus.CANCELED
                sub.canceled_at = sub.grace_end
                sub.next_retry_at = None
                sub.history.append(SubscriptionEvent(sub.grace_end, "canceled", "dunning grace"))
                actions.append(DunningAction(sub.id, "canceled", sub.dunning_attempts, at))
                continue
            offsets = self.dunning.retry_offsets_days
            while (
                sub.next_retry_at is not None
                and sub.next_retry_at <= at
                and sub.dunning_attempts < len(offsets)
            ):
                retry_at = sub.next_retry_at
                sub.dunning_attempts += 1
                sub.history.append(
                    SubscriptionEvent(retry_at, "dunning_retry", str(sub.dunning_attempts))
                )
                actions.append(DunningAction(sub.id, "retry", sub.dunning_attempts, retry_at))
                if sub.dunning_attempts < len(offsets) and sub.dunning_started_at is not None:
                    sub.next_retry_at = sub.dunning_started_at + timedelta(
                        days=offsets[sub.dunning_attempts]
                    )
                else:
                    sub.next_retry_at = None
        return actions

    # -- entitlements & MRR --------------------------------------------------
    def _entitled_now(self, sub: Subscription, at: datetime) -> bool:
        if sub.status in (SubscriptionStatus.TRIALING, SubscriptionStatus.ACTIVE):
            # A scheduled cancel keeps access until the period actually ends.
            return not (sub.cancel_at_period_end and at >= sub.current_period_end)
        if sub.status is SubscriptionStatus.PAST_DUE:
            return sub.grace_end is None or at < sub.grace_end
        return False

    def has_entitlement(
        self, customer_id: str, entitlement: str, *, now: datetime | None = None
    ) -> bool:
        at = self._now(now)
        wanted = str(entitlement).strip().lower()
        return any(
            wanted in self.get_plan(sub.plan_id).entitlements and self._entitled_now(sub, at)
            for sub in self.subscriptions_for(customer_id)
        )

    def customer_entitlements(
        self, customer_id: str, *, now: datetime | None = None
    ) -> frozenset[str]:
        at = self._now(now)
        granted: set[str] = set()
        for sub in self.subscriptions_for(customer_id):
            if self._entitled_now(sub, at):
                granted |= self.get_plan(sub.plan_id).entitlements
        return frozenset(granted)

    def mrr(self, *, include_trialing: bool = False) -> dict[str, Decimal]:
        """Monthly recurring revenue per currency (yearly plans count price/12).

        Only ``active`` subscriptions count by default; ``past_due`` never
        does. Decimal division, unrounded to minor units (repeating
        fractions use the Decimal context precision).
        """
        totals: dict[str, Decimal] = {}
        for sub in self._subs.values():
            counted = sub.status is SubscriptionStatus.ACTIVE or (
                include_trialing and sub.status is SubscriptionStatus.TRIALING
            )
            if not counted:
                continue
            plan = self.get_plan(sub.plan_id)
            monthly = plan.price if plan.interval is BillingInterval.MONTHLY else plan.price / 12
            totals[plan.currency] = totals.get(plan.currency, Decimal(0)) + monthly
        return totals

    def arr(self, *, include_trialing: bool = False) -> dict[str, Decimal]:
        return {
            cur: value * 12 for cur, value in self.mrr(include_trialing=include_trialing).items()
        }
