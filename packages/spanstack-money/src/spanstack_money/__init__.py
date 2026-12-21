"""Spanstack Money: Decimal money, currencies, en/fa/ps formatting, FX."""

from .currency import Currency, get_currency, is_known_currency, list_currencies, register_currency
from .errors import (
    CurrencyMismatchError,
    InvalidMoneyError,
    MoneyError,
    RateNotFoundError,
    UnknownCurrencyError,
)
from .formatting import format_money, supported_locales
from .fx import (
    CallableRateProvider,
    ExchangeRateProvider,
    MockRateProvider,
    StaticRateProvider,
    convert,
)
from .money import Money

__version__ = "0.17.0-alpha"

__all__ = [
    "CallableRateProvider",
    "Currency",
    "CurrencyMismatchError",
    "ExchangeRateProvider",
    "InvalidMoneyError",
    "MockRateProvider",
    "Money",
    "MoneyError",
    "RateNotFoundError",
    "StaticRateProvider",
    "UnknownCurrencyError",
    "__version__",
    "convert",
    "format_money",
    "get_currency",
    "is_known_currency",
    "list_currencies",
    "register_currency",
    "supported_locales",
]
