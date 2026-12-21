"""In-memory loyalty domain core: points, tiers, expiring lots, coupons.

Global-first: no locale, timezone or currency defaults. Every datetime must
be timezone-aware, earn/redeem name their currency explicitly (3-letter
code), and money/rates are ``Decimal`` (floats are rejected). Points are
whole units. There is no FX: the earn rate applies to the amount as given,
whatever its currency, and a redemption's value is denominated in the
currency the caller names — the host owns conversion policy.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import ROUND_FLOOR, Decimal, InvalidOperation
from enum import StrEnum

from .errors import (
    CouponError,
    DuplicateError,
    InsufficientPointsError,
    NotFoundError,
    ValidationError,
)

_CURRENCY_RE = re.compile(r"^[A-Za-z]{3}$")
_CODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{2,63}$")


def _require_aware(value: datetime, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValidationError(f"{name} must be a timezone-aware datetime")
    return value


def _decimal(value: Decimal | int | str, name: str, *, positive: bool = True) -> Decimal:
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


def _points(value: int, name: str = "points", *, allow_zero: bool = False) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{name} must be a whole number of points")
    if value < 0 or (value == 0 and not allow_zero):
        raise ValidationError(f"{name} must be {'non-negative' if allow_zero else 'positive'}")
    return value


@dataclass(frozen=True)
class Tier:
    """A loyalty tier: reached at ``threshold`` lifetime-earned points."""

    name: str
    threshold: int
    multiplier: Decimal = Decimal(1)  # earn multiplier while in this tier

    def __post_init__(self) -> None:
        if not str(self.name).strip():
            raise ValidationError("tier name must not be blank")
        _points(self.threshold, "tier threshold", allow_zero=True)
        object.__setattr__(self, "multiplier", _decimal(self.multiplier, "tier multiplier"))


@dataclass(frozen=True)
class TierProgress:
    current: Tier
    next_tier: Tier | None
    points_to_next: int  # lifetime points still needed; 0 at the top tier
    fraction: Decimal  # progress through the current tier, 0..1 (1 at top)


@dataclass
class PointsLot:
    """One earn event's points, consumed FIFO (earliest expiry first)."""

    id: str
    customer_id: str
    points: int  # originally earned
    remaining: int
    earned_at: datetime
    expires_at: datetime | None = None
    category: str | None = None


@dataclass(frozen=True)
class LedgerEntry:
    id: str
    customer_id: str
    kind: str  # earn | redeem | expire | coupon | adjust
    points: int  # signed delta
    balance_after: int
    at: datetime
    detail: str = ""


@dataclass
class Account:
    customer_id: str
    created_at: datetime
    lifetime_earned: int = 0  # drives tiers; redemption/expiry never reduce it
    lots: list[PointsLot] = field(default_factory=list)
    ledger: list[LedgerEntry] = field(default_factory=list)


@dataclass(frozen=True)
class EarnResult:
    customer_id: str
    points: int
    balance: int
    tier: Tier
    lot_id: str | None  # None when the amount earned 0 points (floored)


@dataclass(frozen=True)
class Redemption:
    customer_id: str
    points: int
    value: Decimal  # discount value in ``currency``
    currency: str
    balance: int


class CouponStatus(StrEnum):
    ACTIVE = "active"
    REDEEMED = "redeemed"
    EXPIRED = "expired"


@dataclass
class Coupon:
    code: str
    customer_id: str
    points_spent: int
    value: Decimal
    currency: str
    issued_at: datetime
    expires_at: datetime | None = None
    status: CouponStatus = CouponStatus.ACTIVE
    redeemed_at: datetime | None = None


@dataclass(frozen=True)
class ExpiryResult:
    customer_id: str
    points_expired: int
    balance: int


class Loyalty:
    """A points program. ``clock`` is injected for testability.

    Earn: ``floor(amount * points_per_unit * category_multiplier *
    tier_multiplier)`` — the tier is the one held *before* the earn.
    Redeem/coupon value: ``points * value_per_point`` in the named currency.
    """

    def __init__(
        self,
        *,
        points_per_unit: Decimal | int | str = 1,
        value_per_point: Decimal | int | str = "0.01",
        category_multipliers: Mapping[str, Decimal | int | str] | None = None,
        tiers: Iterable[Tier] | None = None,
        default_expiry_days: int | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.points_per_unit = _decimal(points_per_unit, "points_per_unit")
        self.value_per_point = _decimal(value_per_point, "value_per_point")
        self._categories: dict[str, Decimal] = {}
        for name, multiplier in (category_multipliers or {}).items():
            self.set_category_multiplier(name, multiplier)
        tier_list = sorted(tiers or [Tier("member", 0)], key=lambda t: t.threshold)
        if tier_list[0].threshold != 0:
            raise ValidationError("the lowest tier must start at threshold 0")
        if len({t.threshold for t in tier_list}) != len(tier_list):
            raise ValidationError("tier thresholds must be unique")
        if len({t.name.strip().lower() for t in tier_list}) != len(tier_list):
            raise ValidationError("tier names must be unique")
        self.tiers: tuple[Tier, ...] = tuple(tier_list)
        if default_expiry_days is not None:
            _points(default_expiry_days, "default_expiry_days")
        self.default_expiry_days = default_expiry_days
        self._clock = clock or (lambda: datetime.now(UTC))
        self._accounts: dict[str, Account] = {}
        self._coupons: dict[str, Coupon] = {}
        self._seq = {"lot": 0, "entry": 0, "coupon": 0}

    def _now(self, now: datetime | None) -> datetime:
        return _require_aware(now if now is not None else self._clock(), "now")

    def _next_id(self, kind: str) -> str:
        self._seq[kind] += 1
        return f"{kind}-{self._seq[kind]}"

    # -- configuration -------------------------------------------------------
    def set_category_multiplier(self, category: str, multiplier: Decimal | int | str) -> None:
        if not str(category).strip():
            raise ValidationError("category must not be blank")
        self._categories[str(category).strip().lower()] = _decimal(
            multiplier, "category multiplier"
        )

    def category_multiplier(self, category: str | None) -> Decimal:
        if category is None:
            return Decimal(1)
        return self._categories.get(str(category).strip().lower(), Decimal(1))

    # -- accounts --------------------------------------------------------------
    def open_account(self, customer_id: str, *, now: datetime | None = None) -> Account:
        if not str(customer_id).strip():
            raise ValidationError("customer_id must not be blank")
        customer_id = str(customer_id).strip()
        if customer_id in self._accounts:
            raise DuplicateError(f"account already exists: {customer_id}")
        account = Account(customer_id=customer_id, created_at=self._now(now))
        self._accounts[customer_id] = account
        return account

    def get_account(self, customer_id: str) -> Account:
        try:
            return self._accounts[customer_id]
        except KeyError as exc:
            raise NotFoundError(f"unknown account: {customer_id}") from exc

    def _account_or_open(self, customer_id: str, at: datetime) -> Account:
        if customer_id not in self._accounts:
            self.open_account(customer_id, now=at)
        return self._accounts[customer_id]

    def balance(self, customer_id: str, *, now: datetime | None = None) -> int:
        """Spendable points; lots past expiry do not count, swept or not."""
        at = self._now(now)
        account = self.get_account(customer_id)
        return sum(
            lot.remaining for lot in account.lots if lot.expires_at is None or lot.expires_at > at
        )

    def ledger(self, customer_id: str) -> list[LedgerEntry]:
        return list(self.get_account(customer_id).ledger)

    def lots(self, customer_id: str, *, open_only: bool = False) -> list[PointsLot]:
        lots = self.get_account(customer_id).lots
        return [lot for lot in lots if lot.remaining > 0] if open_only else list(lots)

    def _record(
        self, account: Account, kind: str, delta: int, at: datetime, detail: str = ""
    ) -> LedgerEntry:
        entry = LedgerEntry(
            id=self._next_id("entry"),
            customer_id=account.customer_id,
            kind=kind,
            points=delta,
            balance_after=self.balance(account.customer_id, now=at),
            at=at,
            detail=detail,
        )
        account.ledger.append(entry)
        return entry

    # -- tiers -----------------------------------------------------------------
    def tier_for(self, customer_id: str) -> Tier:
        lifetime = self.get_account(customer_id).lifetime_earned
        current = self.tiers[0]
        for tier in self.tiers:
            if lifetime >= tier.threshold:
                current = tier
        return current

    def tier_progress(self, customer_id: str) -> TierProgress:
        lifetime = self.get_account(customer_id).lifetime_earned
        current = self.tier_for(customer_id)
        index = self.tiers.index(current)
        if index == len(self.tiers) - 1:
            return TierProgress(current, None, 0, Decimal(1))
        nxt = self.tiers[index + 1]
        span = Decimal(nxt.threshold - current.threshold)
        fraction = Decimal(lifetime - current.threshold) / span
        return TierProgress(current, nxt, nxt.threshold - lifetime, fraction)

    # -- earn / redeem -----------------------------------------------------------
    def _expiry(
        self, at: datetime, expires_at: datetime | None, expires_in_days: int | None
    ) -> datetime | None:
        if expires_at is not None and expires_in_days is not None:
            raise ValidationError("pass expires_at or expires_in_days, not both")
        if expires_at is not None:
            expiry = _require_aware(expires_at, "expires_at")
        elif expires_in_days is not None:
            expiry = at + timedelta(days=_points(expires_in_days, "expires_in_days"))
        elif self.default_expiry_days is not None:
            expiry = at + timedelta(days=self.default_expiry_days)
        else:
            return None
        if expiry <= at:
            raise ValidationError("expiry must be in the future")
        return expiry

    def earn(
        self,
        customer_id: str,
        amount: Decimal | int | str,
        currency: str,
        *,
        category: str | None = None,
        expires_at: datetime | None = None,
        expires_in_days: int | None = None,
        now: datetime | None = None,
    ) -> EarnResult:
        """Earn on a spend amount; auto-opens the account. Points floor."""
        at = self._now(now)
        if not str(customer_id).strip():
            raise ValidationError("customer_id must not be blank")
        customer_id = str(customer_id).strip()
        spend = _decimal(amount, "amount")
        code = _currency(currency)
        account = self._account_or_open(customer_id, at)
        tier = self.tier_for(customer_id)
        raw = spend * self.points_per_unit * self.category_multiplier(category) * tier.multiplier
        points = int(raw.to_integral_value(rounding=ROUND_FLOOR))
        if points == 0:
            return EarnResult(customer_id, 0, self.balance(customer_id, now=at), tier, None)
        lot = PointsLot(
            id=self._next_id("lot"),
            customer_id=customer_id,
            points=points,
            remaining=points,
            earned_at=at,
            expires_at=self._expiry(at, expires_at, expires_in_days),
            category=str(category).strip().lower() if category else None,
        )
        account.lots.append(lot)
        account.lifetime_earned += points
        self._record(account, "earn", points, at, f"{spend} {code}")
        return EarnResult(
            customer_id,
            points,
            self.balance(customer_id, now=at),
            self.tier_for(customer_id),
            lot.id,
        )

    def _consume_fifo(self, account: Account, points: int, at: datetime) -> None:
        """Spend lots earliest-expiry-first (never-expiring last). Caller checks funds."""
        spendable = [
            lot
            for lot in account.lots
            if lot.remaining > 0 and (lot.expires_at is None or lot.expires_at > at)
        ]
        spendable.sort(
            key=lambda lot: (lot.expires_at is None, lot.expires_at or lot.earned_at, lot.earned_at)
        )
        left = points
        for lot in spendable:
            take = min(lot.remaining, left)
            lot.remaining -= take
            left -= take
            if left == 0:
                break
        if left:  # pragma: no cover - guarded by balance checks
            raise InsufficientPointsError(f"balance cannot cover {points} points")

    def _spend(
        self, customer_id: str, points: int, kind: str, at: datetime, detail: str
    ) -> Account:
        _points(points)
        account = self.get_account(customer_id)
        available = self.balance(customer_id, now=at)
        if points > available:
            raise InsufficientPointsError(
                f"{customer_id} has {available} points, cannot spend {points}"
            )
        self._consume_fifo(account, points, at)
        self._record(account, kind, -points, at, detail)
        return account

    def redeem(
        self, customer_id: str, points: int, currency: str, *, now: datetime | None = None
    ) -> Redemption:
        """Spend points for a discount value in ``currency``. Never negative."""
        at = self._now(now)
        code = _currency(currency)
        self._spend(customer_id, points, "redeem", at, code)
        return Redemption(
            customer_id=customer_id,
            points=points,
            value=Decimal(points) * self.value_per_point,
            currency=code,
            balance=self.balance(customer_id, now=at),
        )

    def adjust(
        self,
        customer_id: str,
        delta: int,
        *,
        reason: str = "",
        expires_at: datetime | None = None,
        expires_in_days: int | None = None,
        now: datetime | None = None,
    ) -> int:
        """Manual correction; positive adds a lot, negative spends FIFO.

        Positive adjustments count toward lifetime/tier (documented choice);
        a negative adjustment beyond the balance raises. Returns balance.
        """
        at = self._now(now)
        if isinstance(delta, bool) or not isinstance(delta, int) or delta == 0:
            raise ValidationError("delta must be a non-zero whole number of points")
        if not str(customer_id).strip():
            raise ValidationError("customer_id must not be blank")
        customer_id = str(customer_id).strip()
        account = self._account_or_open(customer_id, at)
        if delta > 0:
            lot = PointsLot(
                id=self._next_id("lot"),
                customer_id=customer_id,
                points=delta,
                remaining=delta,
                earned_at=at,
                expires_at=self._expiry(at, expires_at, expires_in_days),
                category="adjustment",
            )
            account.lots.append(lot)
            account.lifetime_earned += delta
            self._record(account, "adjust", delta, at, reason)
        else:
            self._spend(customer_id, -delta, "adjust", at, reason)
        return self.balance(customer_id, now=at)

    # -- expiry ------------------------------------------------------------------
    def expire_points(self, now: datetime | None = None) -> list[ExpiryResult]:
        """Sweep every account: lots at/past expiry lose their remainder."""
        at = self._now(now)
        results: list[ExpiryResult] = []
        for account in self._accounts.values():
            expired = 0
            for lot in account.lots:
                if lot.remaining > 0 and lot.expires_at is not None and lot.expires_at <= at:
                    expired += lot.remaining
                    lot.remaining = 0
            if expired:
                self._record(account, "expire", -expired, at, "points expired")
                results.append(
                    ExpiryResult(
                        account.customer_id, expired, self.balance(account.customer_id, now=at)
                    )
                )
        return results

    # -- coupons -------------------------------------------------------------------
    def issue_coupon(
        self,
        customer_id: str,
        points: int,
        currency: str,
        *,
        code: str | None = None,
        expires_at: datetime | None = None,
        expires_in_days: int | None = None,
        now: datetime | None = None,
    ) -> Coupon:
        """Convert points into a single-use coupon (spends the points now)."""
        at = self._now(now)
        code_currency = _currency(currency)
        if code is None:
            self._seq["coupon"] += 1
            coupon_code = f"LOYAL-{self._seq['coupon']:04d}"
        else:
            coupon_code = str(code).strip().upper()
            if not _CODE_RE.match(coupon_code):
                raise ValidationError(f"invalid coupon code: {code!r}")
        if coupon_code in self._coupons:
            raise DuplicateError(f"coupon code already exists: {coupon_code}")
        expiry = (
            self._expiry(at, expires_at, expires_in_days)
            if (expires_at is not None or expires_in_days is not None)
            else None
        )
        self._spend(customer_id, points, "coupon", at, coupon_code)
        coupon = Coupon(
            code=coupon_code,
            customer_id=customer_id,
            points_spent=points,
            value=Decimal(points) * self.value_per_point,
            currency=code_currency,
            issued_at=at,
            expires_at=expiry,
        )
        self._coupons[coupon_code] = coupon
        return coupon

    def get_coupon(self, code: str) -> Coupon:
        try:
            return self._coupons[str(code).strip().upper()]
        except KeyError as exc:
            raise NotFoundError(f"unknown coupon: {code}") from exc

    def redeem_coupon(self, code: str, *, now: datetime | None = None) -> Coupon:
        """Redeem once; a second use or an expired coupon raises CouponError."""
        at = self._now(now)
        coupon = self.get_coupon(code)
        if coupon.status is CouponStatus.REDEEMED:
            raise CouponError(f"coupon already redeemed: {coupon.code}")
        if coupon.expires_at is not None and at >= coupon.expires_at:
            coupon.status = CouponStatus.EXPIRED
            raise CouponError(f"coupon expired: {coupon.code}")
        coupon.status = CouponStatus.REDEEMED
        coupon.redeemed_at = at
        return coupon
