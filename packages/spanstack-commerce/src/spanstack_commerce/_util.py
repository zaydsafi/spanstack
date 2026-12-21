"""Shared internal helpers: half-up money quantization, quantity checks."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from spanstack_money import Money

from .errors import CommerceError

ROUNDING = ROUND_HALF_UP


def quantize(money: Money) -> Money:
    """Round to the currency's minor units, half-up (commerce convention)."""
    return money.quantize(rounding=ROUNDING)


def zero(currency: str) -> Money:
    return Money(Decimal(0), currency)


def require_quantity(
    quantity: int,
    *,
    allow_zero: bool = False,
    what: str = "quantity",
    error: type[CommerceError] = CommerceError,
) -> int:
    if isinstance(quantity, bool) or not isinstance(quantity, int):
        raise error(f"{what} must be an int, got {quantity!r}")
    if quantity < 0 or (quantity == 0 and not allow_zero):
        bound = ">= 0" if allow_zero else "> 0"
        raise error(f"{what} must be {bound}, got {quantity}")
    return quantity
