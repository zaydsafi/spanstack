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


# code, name, minor units, symbol. Minor units follow ISO 4217 (so e.g.
# HUF is 2 here even though fillér coins are long gone, and JPY/KRW/VND/
# CLP/ISK/IRR are 0 while KWD/BHD/OMR/JOD/IQD are 3). This is a major-
# currencies subset, not the full ISO list; register_currency() adds more.
# Symbols are the common short form and are not unique (many dollars use
# "$"); use the code when the distinction matters.
_BUILTIN = [
    ("AFN", "Afghan afghani", 2, "؋"),
    ("USD", "US dollar", 2, "$"),
    ("EUR", "Euro", 2, "€"),
    ("GBP", "Pound sterling", 2, "£"),
    ("JPY", "Japanese yen", 0, "¥"),
    ("CNY", "Chinese yuan", 2, "¥"),
    ("CHF", "Swiss franc", 2, "CHF"),
    ("CAD", "Canadian dollar", 2, "$"),
    ("AUD", "Australian dollar", 2, "$"),
    ("NZD", "New Zealand dollar", 2, "$"),
    ("HKD", "Hong Kong dollar", 2, "HK$"),
    ("SGD", "Singapore dollar", 2, "S$"),
    ("KRW", "South Korean won", 0, "₩"),
    ("TWD", "Taiwan dollar", 2, "NT$"),
    ("INR", "Indian rupee", 2, "₹"),
    ("PKR", "Pakistani rupee", 2, "Rs"),
    ("BDT", "Bangladeshi taka", 2, "৳"),
    ("NPR", "Nepalese rupee", 2, "Rs"),
    ("LKR", "Sri Lankan rupee", 2, "Rs"),
    ("THB", "Thai baht", 2, "฿"),
    ("MYR", "Malaysian ringgit", 2, "RM"),
    ("IDR", "Indonesian rupiah", 2, "Rp"),
    ("PHP", "Philippine peso", 2, "₱"),
    ("VND", "Vietnamese dong", 0, "₫"),
    ("AED", "UAE dirham", 2, "د.إ"),
    ("SAR", "Saudi riyal", 2, "ر.س"),
    ("QAR", "Qatari riyal", 2, "ر.ق"),
    ("KWD", "Kuwaiti dinar", 3, "د.ك"),
    ("BHD", "Bahraini dinar", 3, "د.ب"),
    ("OMR", "Omani rial", 3, "ر.ع."),
    ("JOD", "Jordanian dinar", 3, "د.أ"),
    ("IQD", "Iraqi dinar", 3, "د.ع"),
    ("ILS", "Israeli new shekel", 2, "₪"),
    ("EGP", "Egyptian pound", 2, "E£"),
    ("TRY", "Turkish lira", 2, "₺"),
    ("IRR", "Iranian rial", 0, "﷼"),
    ("RUB", "Russian ruble", 2, "₽"),
    ("UAH", "Ukrainian hryvnia", 2, "₴"),
    ("PLN", "Polish zloty", 2, "zł"),
    ("CZK", "Czech koruna", 2, "Kč"),
    ("HUF", "Hungarian forint", 2, "Ft"),
    ("RON", "Romanian leu", 2, "lei"),
    ("BGN", "Bulgarian lev", 2, "лв"),
    ("RSD", "Serbian dinar", 2, "дин."),
    ("SEK", "Swedish krona", 2, "kr"),
    ("NOK", "Norwegian krone", 2, "kr"),
    ("DKK", "Danish krone", 2, "kr"),
    ("ISK", "Icelandic krona", 0, "kr"),
    ("ZAR", "South African rand", 2, "R"),
    ("NGN", "Nigerian naira", 2, "₦"),
    ("KES", "Kenyan shilling", 2, "KSh"),
    ("MAD", "Moroccan dirham", 2, "د.م."),
    ("DZD", "Algerian dinar", 2, "د.ج"),
    ("GHS", "Ghanaian cedi", 2, "GH₵"),
    ("ETB", "Ethiopian birr", 2, "Br"),
    ("BRL", "Brazilian real", 2, "R$"),
    ("MXN", "Mexican peso", 2, "$"),
    ("ARS", "Argentine peso", 2, "$"),
    ("CLP", "Chilean peso", 0, "$"),
    ("COP", "Colombian peso", 2, "$"),
    ("PEN", "Peruvian sol", 2, "S/"),
    ("KZT", "Kazakh tenge", 2, "₸"),
    ("UZS", "Uzbek som", 2, "so'm"),
    ("TJS", "Tajik somoni", 2, "SM"),
    ("AZN", "Azerbaijani manat", 2, "₼"),
    ("GEL", "Georgian lari", 2, "₾"),
    ("AMD", "Armenian dram", 2, "֏"),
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
