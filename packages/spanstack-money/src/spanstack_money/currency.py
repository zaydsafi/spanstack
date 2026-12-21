"""Currency registry: ISO-4217 code, minor units (decimal places) and symbol."""

from __future__ import annotations

from dataclasses import dataclass

from .errors import InvalidMoneyError, UnknownCurrencyError


@dataclass(frozen=True)
class Currency:
    code: str
    name: str
    minor_units: int  # decimal places, e.g. 2 for USD cents, 0 for JPY
    symbol: str

    def __post_init__(self) -> None:
        code = self.code.strip().upper()
        if len(code) != 3 or not code.isalpha():
            raise InvalidMoneyError(f"currency code must be 3 letters, got {self.code!r}")
        if not 0 <= self.minor_units <= 6:
            raise InvalidMoneyError("minor_units must be between 0 and 6")
        object.__setattr__(self, "code", code)

    @property
    def quantum_exponent(self) -> int:
        return -self.minor_units


# code, name, minor units, symbol. Minor units follow ISO 4217.
_BUILTIN = [
    ("AFN", "Afghan afghani", 2, "؋"),
    ("USD", "US dollar", 2, "$"),
    ("EUR", "Euro", 2, "€"),
    ("GBP", "Pound sterling", 2, "£"),
    ("INR", "Indian rupee", 2, "₹"),
    ("PKR", "Pakistani rupee", 2, "Rs"),
    ("AED", "UAE dirham", 2, "د.إ"),
    ("SAR", "Saudi riyal", 2, "ر.س"),
    ("IRR", "Iranian rial", 0, "﷼"),
    ("TRY", "Turkish lira", 2, "₺"),
    ("CNY", "Chinese yuan", 2, "¥"),
    ("JPY", "Japanese yen", 0, "¥"),
    ("KWD", "Kuwaiti dinar", 3, "د.ك"),
    ("BDT", "Bangladeshi taka", 2, "৳"),
    ("UZS", "Uzbek som", 2, "so'm"),
    ("TJS", "Tajik somoni", 2, "SM"),
    ("KZT", "Kazakh tenge", 2, "₸"),
    ("CAD", "Canadian dollar", 2, "$"),
    ("AUD", "Australian dollar", 2, "$"),
    ("CHF", "Swiss franc", 2, "CHF"),
]

_REGISTRY: dict[str, Currency] = {c[0]: Currency(*c) for c in _BUILTIN}


def get_currency(code: str | Currency) -> Currency:
    """Look up a currency by code (case-insensitive); Currency passes through."""
    if isinstance(code, Currency):
        return code
    try:
        return _REGISTRY[code.strip().upper()]
    except (KeyError, AttributeError):
        raise UnknownCurrencyError(f"unknown currency: {code!r}") from None


def register_currency(currency: Currency, *, replace: bool = False) -> Currency:
    """Add a custom currency to the registry (process-local)."""
    if currency.code in _REGISTRY and not replace:
        raise InvalidMoneyError(f"currency {currency.code} already registered")
    _REGISTRY[currency.code] = currency
    return currency


def list_currencies() -> list[Currency]:
    return [_REGISTRY[code] for code in sorted(_REGISTRY)]


def is_known_currency(code: str) -> bool:
    return isinstance(code, str) and code.strip().upper() in _REGISTRY
