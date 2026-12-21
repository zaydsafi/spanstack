"""Errors for spanstack-money."""


class MoneyError(Exception):
    """Base error for this package."""


class CurrencyMismatchError(MoneyError):
    """Raised when an operation mixes two different currencies."""


class UnknownCurrencyError(MoneyError):
    """Raised for a currency code that is not in the registry."""


class RateNotFoundError(MoneyError):
    """Raised when no exchange rate is available for a currency pair."""


class InvalidMoneyError(MoneyError, ValueError):
    """Raised for malformed amounts, ratios or serialized money."""
