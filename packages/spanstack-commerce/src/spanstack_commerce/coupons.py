"""Coupons / discounts: percent or fixed, with guards.

Guards: minimum subtotal, validity window (``starts_at`` / ``expires_at``,
timezone-aware), total usage limit and per-customer usage limit.
:meth:`Coupon.discount_for` only *computes* the discount; usage is counted
when :meth:`Coupon.redeem` is called (checkout does that on order placement,
so abandoned carts do not burn uses).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from enum import Enum

from spanstack_money import CurrencyMismatchError, Money

from ._util import ROUNDING, quantize
from .errors import CouponError, CouponExpiredError, CouponMinimumError, CouponUsageError


class CouponKind(Enum):
    PERCENT = "percent"
    FIXED = "fixed"


def _require_aware(value: datetime | None, what: str) -> None:
    if value is not None and (value.tzinfo is None or value.utcoffset() is None):
        raise CouponError(f"{what} must be a timezone-aware datetime, got {value!r}")


@dataclass
class Coupon:
    """A discount code.

    ``value`` is a percent (``Decimal('10')`` = 10% off) for
    :attr:`CouponKind.PERCENT`, or a :class:`Money` amount for
    :attr:`CouponKind.FIXED`. Percent must be in ``(0, 100]``.
    """

    code: str
    kind: CouponKind
    value: Decimal | Money
    min_subtotal: Money | None = None
    starts_at: datetime | None = None
    expires_at: datetime | None = None
    max_uses: int | None = None
    max_uses_per_customer: int | None = None
    active: bool = True
    used_count: int = 0
    _uses_by_customer: dict[str, int] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.code, str) or not self.code.strip():
            raise CouponError("coupon code must be a non-empty string")
        self.code = self.code.strip().upper()
        if isinstance(self.kind, str):
            try:
                self.kind = CouponKind(self.kind)
            except ValueError:
                raise CouponError(f"unknown coupon kind: {self.kind!r}") from None
        if self.kind is CouponKind.PERCENT:
            if isinstance(self.value, (bool, float, Money)):
                raise CouponError("percent coupon value must be Decimal/int/str")
            self.value = Decimal(self.value)
            if not self.value.is_finite() or not (Decimal(0) < self.value <= Decimal(100)):
                raise CouponError(f"percent must be in (0, 100], got {self.value}")
        else:
            if not isinstance(self.value, Money):
                raise CouponError("fixed coupon value must be Money")
            if not self.value.is_positive:
                raise CouponError("fixed coupon value must be positive")
            self.value = quantize(self.value)
        _require_aware(self.starts_at, "starts_at")
        _require_aware(self.expires_at, "expires_at")
        if self.starts_at and self.expires_at and self.expires_at <= self.starts_at:
            raise CouponError("expires_at must be after starts_at")
        for name, limit in (
            ("max_uses", self.max_uses),
            ("max_uses_per_customer", self.max_uses_per_customer),
        ):
            if limit is not None and (
                isinstance(limit, bool) or not isinstance(limit, int) or limit < 1
            ):
                raise CouponError(f"{name} must be a positive int or None")
        if self.min_subtotal is not None and self.min_subtotal.is_negative:
            raise CouponError("min_subtotal must not be negative")

    # -- validation ---------------------------------------------------------
    def validate(
        self,
        subtotal: Money,
        *,
        now: datetime | None = None,
        customer_id: str | None = None,
    ) -> None:
        """Raise a :class:`CouponError` subclass if the coupon cannot apply."""
        if not self.active:
            raise CouponError(f"coupon {self.code!r} is not active")
        moment = now or datetime.now(UTC)
        _require_aware(moment, "now")
        if self.starts_at and moment < self.starts_at:
            raise CouponExpiredError(f"coupon {self.code!r} is not active yet")
        if self.expires_at and moment >= self.expires_at:
            raise CouponExpiredError(f"coupon {self.code!r} expired at {self.expires_at}")
        if self.min_subtotal is not None:
            if subtotal.currency != self.min_subtotal.currency:
                raise CurrencyMismatchError(
                    f"coupon minimum is {self.min_subtotal.currency}, cart is {subtotal.currency}"
                )
            if subtotal < self.min_subtotal:
                raise CouponMinimumError(
                    f"coupon {self.code!r} needs a subtotal of at least "
                    f"{self.min_subtotal}, got {subtotal}"
                )
        if self.max_uses is not None and self.used_count >= self.max_uses:
            raise CouponUsageError(f"coupon {self.code!r} usage limit reached")
        if (
            self.max_uses_per_customer is not None
            and customer_id is not None
            and self._uses_by_customer.get(customer_id, 0) >= self.max_uses_per_customer
        ):
            raise CouponUsageError(
                f"coupon {self.code!r} per-customer usage limit reached for {customer_id!r}"
            )

    def is_valid(self, subtotal: Money, **kwargs: object) -> bool:
        try:
            self.validate(subtotal, **kwargs)  # type: ignore[arg-type]
        except CouponError:
            return False
        return True

    # -- discount math --------------------------------------------------------
    def discount_for(
        self,
        subtotal: Money,
        *,
        now: datetime | None = None,
        customer_id: str | None = None,
    ) -> Money:
        """Discount amount for ``subtotal`` (validated, capped at subtotal).

        Percent: ``subtotal * percent / 100``, quantized half-up.
        Fixed: the fixed amount, but never more than the subtotal.
        """
        self.validate(subtotal, now=now, customer_id=customer_id)
        if subtotal.is_negative:
            raise CouponError("subtotal must not be negative")
        if self.kind is CouponKind.PERCENT:
            assert isinstance(self.value, Decimal)
            return subtotal.percentage(self.value, rounding=ROUNDING)
        assert isinstance(self.value, Money)
        if self.value.currency != subtotal.currency:
            raise CurrencyMismatchError(
                f"coupon is {self.value.currency}, cart is {subtotal.currency}"
            )
        return min(self.value, quantize(subtotal))

    def redeem(self, customer_id: str | None = None) -> None:
        """Count one use. Call only once the order is actually placed."""
        if self.max_uses is not None and self.used_count >= self.max_uses:
            raise CouponUsageError(f"coupon {self.code!r} usage limit reached")
        if (
            self.max_uses_per_customer is not None
            and customer_id is not None
            and self._uses_by_customer.get(customer_id, 0) >= self.max_uses_per_customer
        ):
            raise CouponUsageError(
                f"coupon {self.code!r} per-customer usage limit reached for {customer_id!r}"
            )
        self.used_count += 1
        if customer_id is not None:
            self._uses_by_customer[customer_id] = self._uses_by_customer.get(customer_id, 0) + 1

    def uses_by(self, customer_id: str) -> int:
        return self._uses_by_customer.get(customer_id, 0)

    @classmethod
    def percent(cls, code: str, percent: Decimal | int | str, **kwargs: object) -> Coupon:
        return cls(code=code, kind=CouponKind.PERCENT, value=Decimal(str(percent)), **kwargs)  # type: ignore[arg-type]

    @classmethod
    def fixed(cls, code: str, amount: Money, **kwargs: object) -> Coupon:
        return cls(code=code, kind=CouponKind.FIXED, value=amount, **kwargs)  # type: ignore[arg-type]
