"""Shopping cart: add / update / remove lines, exact line totals.

Unit prices are snapshotted into the line when added, so later catalog
price changes do not silently change a cart in progress. All lines share
one currency (the cart's); adding another currency raises.
"""

from __future__ import annotations

from dataclasses import dataclass

from spanstack_money import CurrencyMismatchError, Money

from ._util import quantize, require_quantity, zero
from .catalog import Variant
from .errors import InvalidCartError


@dataclass(frozen=True)
class CartLine:
    sku: str
    quantity: int
    unit_price: Money
    name: str = ""
    weight_grams: int = 0  # per unit

    @property
    def line_total(self) -> Money:
        return quantize(self.unit_price * self.quantity)

    @property
    def total_weight_grams(self) -> int:
        return self.weight_grams * self.quantity


class Cart:
    """A single-currency cart keyed by SKU."""

    def __init__(self, currency: str = "USD") -> None:
        # Money validates/normalizes the currency code.
        self._currency = Money(0, currency).currency
        self._lines: dict[str, CartLine] = {}

    @property
    def currency(self) -> str:
        return self._currency

    def add(
        self,
        variant: Variant,
        quantity: int = 1,
        *,
        name: str = "",
    ) -> CartLine:
        """Add ``quantity`` of a variant; re-adding a SKU merges quantities."""
        if not isinstance(variant, Variant):
            raise InvalidCartError(f"add expects a Variant, got {variant!r}")
        if not variant.active:
            raise InvalidCartError(f"variant {variant.sku!r} is not active")
        require_quantity(quantity, error=InvalidCartError)
        if variant.currency != self._currency:
            raise CurrencyMismatchError(
                f"cart is {self._currency}, variant {variant.sku!r} is {variant.currency}"
            )
        existing = self._lines.get(variant.sku)
        if existing is not None:
            line = CartLine(
                sku=variant.sku,
                quantity=existing.quantity + quantity,
                unit_price=existing.unit_price,  # keep the original snapshot
                name=existing.name,
                weight_grams=existing.weight_grams,
            )
        else:
            line = CartLine(
                sku=variant.sku,
                quantity=quantity,
                unit_price=variant.price,
                name=name or variant.name,
                weight_grams=variant.weight_grams,
            )
        self._lines[variant.sku] = line
        return line

    def update(self, sku: str, quantity: int) -> CartLine | None:
        """Set a line's quantity; ``quantity == 0`` removes the line."""
        require_quantity(quantity, allow_zero=True, error=InvalidCartError)
        if sku not in self._lines:
            raise InvalidCartError(f"SKU not in cart: {sku!r}")
        if quantity == 0:
            del self._lines[sku]
            return None
        old = self._lines[sku]
        line = CartLine(
            sku=sku,
            quantity=quantity,
            unit_price=old.unit_price,
            name=old.name,
            weight_grams=old.weight_grams,
        )
        self._lines[sku] = line
        return line

    def remove(self, sku: str) -> CartLine:
        try:
            return self._lines.pop(sku)
        except KeyError:
            raise InvalidCartError(f"SKU not in cart: {sku!r}") from None

    def clear(self) -> None:
        self._lines.clear()

    def line(self, sku: str) -> CartLine:
        try:
            return self._lines[sku]
        except KeyError:
            raise InvalidCartError(f"SKU not in cart: {sku!r}") from None

    def lines(self) -> list[CartLine]:
        """Lines in insertion order."""
        return list(self._lines.values())

    @property
    def is_empty(self) -> bool:
        return not self._lines

    @property
    def item_count(self) -> int:
        return sum(line.quantity for line in self._lines.values())

    @property
    def total_weight_grams(self) -> int:
        return sum(line.total_weight_grams for line in self._lines.values())

    @property
    def subtotal(self) -> Money:
        total = zero(self._currency)
        for line in self._lines.values():
            total = total + line.line_total
        return quantize(total)

    def __len__(self) -> int:
        return len(self._lines)

    def __contains__(self, sku: object) -> bool:
        return sku in self._lines
