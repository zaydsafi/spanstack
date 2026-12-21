"""Products, variants and SKUs.

A :class:`Product` groups one or more purchasable :class:`Variant`\\ s; each
variant carries the SKU, its own price (a ``spanstack_money.Money``) and an
optional weight used by shipping calculators. A :class:`Catalog` indexes
variants by SKU and refuses duplicate SKUs.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from decimal import Decimal

from spanstack_money import Money

from ._util import quantize
from .errors import DuplicateSKUError, InvalidProductError, UnknownSKUError


@dataclass(frozen=True)
class Variant:
    """One purchasable variant of a product, identified by ``sku``."""

    sku: str
    price: Money
    name: str = ""
    options: tuple[tuple[str, str], ...] = ()
    weight_grams: int = 0
    active: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.sku, str) or not self.sku.strip():
            raise InvalidProductError(f"sku must be a non-empty string, got {self.sku!r}")
        object.__setattr__(self, "sku", self.sku.strip())
        if not isinstance(self.price, Money):
            raise InvalidProductError(f"price must be Money, got {self.price!r}")
        if self.price.is_negative:
            raise InvalidProductError(f"price must not be negative, got {self.price}")
        # Prices are stored quantized (half-up) so line math is exact.
        object.__setattr__(self, "price", quantize(self.price))
        if isinstance(self.options, dict):
            object.__setattr__(self, "options", tuple(sorted(self.options.items())))
        else:
            object.__setattr__(self, "options", tuple(self.options))
        if isinstance(self.weight_grams, bool) or not isinstance(self.weight_grams, int):
            raise InvalidProductError("weight_grams must be an int")
        if self.weight_grams < 0:
            raise InvalidProductError("weight_grams must be >= 0")

    @property
    def currency(self) -> str:
        return self.price.currency

    def options_dict(self) -> dict[str, str]:
        return dict(self.options)


@dataclass(frozen=True)
class Product:
    """A product with at least one variant."""

    name: str
    variants: tuple[Variant, ...]
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    description: str = ""
    active: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise InvalidProductError("product name must be a non-empty string")
        variants = tuple(self.variants)
        if not variants:
            raise InvalidProductError(f"product {self.name!r} needs at least one variant")
        skus = [v.sku for v in variants]
        if len(set(skus)) != len(skus):
            raise DuplicateSKUError(f"duplicate SKU within product {self.name!r}: {skus}")
        currencies = {v.currency for v in variants}
        if len(currencies) != 1:
            raise InvalidProductError(
                f"all variants of {self.name!r} must share a currency, got {sorted(currencies)}"
            )
        object.__setattr__(self, "variants", variants)

    @property
    def currency(self) -> str:
        return self.variants[0].currency

    def variant(self, sku: str) -> Variant:
        for variant in self.variants:
            if variant.sku == sku:
                return variant
        raise UnknownSKUError(sku)


class Catalog:
    """In-memory product catalog indexed by product id and variant SKU."""

    def __init__(self) -> None:
        self._products: dict[str, Product] = {}
        self._by_sku: dict[str, tuple[Product, Variant]] = {}

    def add_product(self, product: Product) -> Product:
        if product.id in self._products:
            raise InvalidProductError(f"duplicate product id: {product.id!r}")
        for variant in product.variants:
            if variant.sku in self._by_sku:
                raise DuplicateSKUError(f"SKU already in catalog: {variant.sku!r}")
        self._products[product.id] = product
        for variant in product.variants:
            self._by_sku[variant.sku] = (product, variant)
        return product

    def get_product(self, product_id: str) -> Product:
        try:
            return self._products[product_id]
        except KeyError:
            raise UnknownSKUError(f"unknown product id: {product_id!r}") from None

    def get_variant(self, sku: str) -> Variant:
        try:
            return self._by_sku[sku][1]
        except KeyError:
            raise UnknownSKUError(sku) from None

    def product_for_sku(self, sku: str) -> Product:
        try:
            return self._by_sku[sku][0]
        except KeyError:
            raise UnknownSKUError(sku) from None

    def has_sku(self, sku: str) -> bool:
        return sku in self._by_sku

    def products(self, *, active_only: bool = False) -> list[Product]:
        out = list(self._products.values())
        return [p for p in out if p.active] if active_only else out

    def variants(self, *, active_only: bool = False) -> list[Variant]:
        out = [variant for _, variant in self._by_sku.values()]
        return [v for v in out if v.active] if active_only else out

    def __len__(self) -> int:
        return len(self._products)

    def __contains__(self, sku: object) -> bool:
        return sku in self._by_sku


def money(amount: Decimal | int | str, currency: str = "USD") -> Money:
    """Convenience constructor re-exported for callers building prices."""
    return quantize(Money(amount, currency))
