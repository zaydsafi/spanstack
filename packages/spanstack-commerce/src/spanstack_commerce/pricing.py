"""Tax, shipping and checkout totals.

Order of operations (this is the contract the tests pin down):

1. **Subtotal** = sum of line totals (``unit_price * quantity`` per line,
   each line quantized half-up to the currency's minor units).
2. **Discount** = coupon discount computed on the subtotal (percent of
   subtotal, quantized half-up; or fixed amount capped at the subtotal).
   Discount is applied *before* tax.
3. **Shipping** = shipping method charge, where any free-shipping
   threshold is compared against the *discounted* subtotal
   (``subtotal - discount``).
4. **Tax** = ``rate`` percent of the discounted subtotal, plus the
   shipping charge too when ``TaxCalculator.applies_to_shipping`` is set.
   Quantized half-up.
5. **Total** = ``subtotal - discount + shipping + tax``.

All money is ``spanstack_money.Money`` over ``Decimal``; floats are
rejected by ``Money`` itself. Every component of
:class:`CheckoutTotals` is quantized half-up, so the components always
add up exactly to the total.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from spanstack_money import CurrencyMismatchError, Money

from ._util import ROUNDING, quantize, zero
from .cart import Cart
from .coupons import Coupon
from .errors import CommerceError, InvalidCartError


@dataclass(frozen=True)
class TaxCalculator:
    """A single flat tax rate, e.g. ``TaxCalculator(rate_percent='8.25')``."""

    rate_percent: Decimal
    name: str = "Tax"
    applies_to_shipping: bool = False

    def __post_init__(self) -> None:
        if isinstance(self.rate_percent, (bool, float)):
            raise CommerceError("rate_percent must be Decimal/int/str, not float")
        rate = Decimal(self.rate_percent)
        if not rate.is_finite() or rate < 0:
            raise CommerceError(f"rate_percent must be >= 0, got {rate}")
        object.__setattr__(self, "rate_percent", rate)

    def tax_for(self, taxable: Money) -> Money:
        return taxable.percentage(self.rate_percent, rounding=ROUNDING)


@dataclass(frozen=True)
class ShippingMethod:
    """Flat rate, optional free-over threshold, optional per-kg surcharge.

    Charge = ``flat`` + ``per_kg * ceil(weight_grams / 1000)``; free
    (zero) when the discounted subtotal reaches ``free_over``.
    """

    name: str
    flat: Money
    free_over: Money | None = None
    per_kg: Money | None = None

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise CommerceError("shipping method name must be non-empty")
        for label, amount in (
            ("flat", self.flat),
            ("free_over", self.free_over),
            ("per_kg", self.per_kg),
        ):
            if amount is None:
                continue
            if not isinstance(amount, Money) or amount.is_negative:
                raise CommerceError(f"{label} must be a non-negative Money")
            if amount.currency != self.flat.currency:
                raise CurrencyMismatchError(f"{label} currency differs from flat rate")
            object.__setattr__(self, label, quantize(amount))

    @property
    def currency(self) -> str:
        return self.flat.currency

    def charge(self, discounted_subtotal: Money, *, weight_grams: int = 0) -> Money:
        if discounted_subtotal.currency != self.currency:
            raise CurrencyMismatchError(
                f"shipping is {self.currency}, cart is {discounted_subtotal.currency}"
            )
        if self.free_over is not None and discounted_subtotal >= self.free_over:
            return zero(self.currency)
        total = self.flat
        if self.per_kg is not None and weight_grams > 0:
            kilos = -(-weight_grams // 1000)  # ceil
            total = total + self.per_kg * kilos
        return quantize(total)


# "Calculator" alias matching the tax/shipping calculator naming.
ShippingCalculator = ShippingMethod


@dataclass(frozen=True)
class CheckoutTotals:
    currency: str
    subtotal: Money
    discount: Money
    shipping: Money
    tax: Money
    total: Money
    coupon_code: str | None = None
    tax_name: str | None = None
    shipping_name: str | None = None

    @property
    def discounted_subtotal(self) -> Money:
        return quantize(self.subtotal - self.discount)

    def to_dict(self) -> dict[str, object]:
        return {
            "currency": self.currency,
            "subtotal": str(self.subtotal.amount),
            "discount": str(self.discount.amount),
            "shipping": str(self.shipping.amount),
            "tax": str(self.tax.amount),
            "total": str(self.total.amount),
            "coupon_code": self.coupon_code,
        }


def checkout(
    cart: Cart,
    *,
    coupon: Coupon | None = None,
    tax: TaxCalculator | None = None,
    shipping: ShippingMethod | None = None,
    now: datetime | None = None,
    customer_id: str | None = None,
) -> CheckoutTotals:
    """Compute checkout totals for ``cart`` (see module docstring for order).

    Pure calculation: it does not redeem the coupon, touch inventory or
    mutate the cart. Use :func:`spanstack_commerce.place_order` for that.
    """
    if cart.is_empty:
        raise InvalidCartError("cannot check out an empty cart")
    currency = cart.currency
    subtotal = cart.subtotal
    discount = (
        coupon.discount_for(subtotal, now=now, customer_id=customer_id)
        if coupon is not None
        else zero(currency)
    )
    discounted = quantize(subtotal - discount)
    shipping_charge = (
        shipping.charge(discounted, weight_grams=cart.total_weight_grams)
        if shipping is not None
        else zero(currency)
    )
    if tax is not None:
        taxable = discounted + shipping_charge if tax.applies_to_shipping else discounted
        tax_charge = tax.tax_for(quantize(taxable))
    else:
        tax_charge = zero(currency)
    total = quantize(discounted + shipping_charge + tax_charge)
    return CheckoutTotals(
        currency=currency,
        subtotal=subtotal,
        discount=quantize(discount),
        shipping=shipping_charge,
        tax=tax_charge,
        total=total,
        coupon_code=coupon.code if coupon is not None else None,
        tax_name=tax.name if tax is not None else None,
        shipping_name=shipping.name if shipping is not None else None,
    )
