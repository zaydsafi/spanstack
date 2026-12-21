"""Exchange-rate providers and conversion. No network in this package:
plug in your own provider (API client, DB table, ...) behind the protocol.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Protocol, runtime_checkable

from .currency import Currency, get_currency
from .errors import InvalidMoneyError, RateNotFoundError
from .money import Money, _to_decimal


@runtime_checkable
class ExchangeRateProvider(Protocol):
    """Returns how many units of ``quote`` one unit of ``base`` buys."""

    def get_rate(self, base: str, quote: str) -> Decimal: ...


class StaticRateProvider:
    """In-memory rates, e.g. ``{("USD", "AFN"): "71.50"}`` or ``{"USD/AFN": "71.5"}``.

    The inverse pair is derived automatically when only one direction is set.
    Also serves as the mock provider for tests/local dev.
    """

    def __init__(
        self, rates: Mapping[tuple[str, str] | str, Decimal | int | str] | None = None
    ) -> None:
        self._rates: dict[tuple[str, str], Decimal] = {}
        for key, value in (rates or {}).items():
            if isinstance(key, str):
                base, _, quote = key.partition("/")
                if not quote:
                    raise InvalidMoneyError(f"rate key must be 'BASE/QUOTE', got {key!r}")
            else:
                base, quote = key
            self.set_rate(base, quote, value)

    def set_rate(self, base: str, quote: str, rate: Decimal | int | str) -> None:
        value = _to_decimal(rate, "rate")
        if value <= 0:
            raise InvalidMoneyError("exchange rate must be positive")
        self._rates[(get_currency(base).code, get_currency(quote).code)] = value

    def get_rate(self, base: str, quote: str) -> Decimal:
        base_code, quote_code = get_currency(base).code, get_currency(quote).code
        if base_code == quote_code:
            return Decimal(1)
        direct = self._rates.get((base_code, quote_code))
        if direct is not None:
            return direct
        inverse = self._rates.get((quote_code, base_code))
        if inverse is not None:
            return Decimal(1) / inverse
        raise RateNotFoundError(f"no rate for {base_code}->{quote_code}")


# Alias: the static provider is the mock used in tests and local development.
MockRateProvider = StaticRateProvider


class CallableRateProvider:
    """Adapt a plain ``fn(base, quote) -> Decimal | None`` to the protocol."""

    def __init__(self, fn: Callable[[str, str], Decimal | int | str | None]) -> None:
        self._fn = fn

    def get_rate(self, base: str, quote: str) -> Decimal:
        if get_currency(base).code == get_currency(quote).code:
            return Decimal(1)
        value = self._fn(get_currency(base).code, get_currency(quote).code)
        if value is None:
            raise RateNotFoundError(f"no rate for {base}->{quote}")
        rate = _to_decimal(value, "rate")
        if rate <= 0:
            raise InvalidMoneyError("exchange rate must be positive")
        return rate


def convert(
    money: Money,
    to_currency: str | Currency,
    provider: ExchangeRateProvider,
    *,
    rounding: str = ROUND_HALF_EVEN,
) -> Money:
    """Convert ``money`` to another currency, quantized to its minor units."""
    target = get_currency(to_currency).code
    if target == money.currency:
        return money.quantize(rounding)
    rate = provider.get_rate(money.currency, target)
    return Money(money.amount * rate, target).quantize(rounding)
