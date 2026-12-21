"""Spanstack Money: Decimal money, 67-currency registry, formatting in
14 locales (en/es/fr/de/pt/ru/ar/ur/hi/zh/ja/tr/fa/ps), and FX."""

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

__version__ = "0.21.0-alpha"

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
