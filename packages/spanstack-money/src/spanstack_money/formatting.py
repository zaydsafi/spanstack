"""Locale formatting for Money: en, fa (Dari/Persian) and ps (Pashto).

fa/ps use Eastern Arabic digits (۰۱۲۳۴۵۶۷۸۹), the Arabic thousands
separator ٬ and decimal separator ٫, with the symbol after the amount.
This is a small built-in table, not full CLDR.
"""

from __future__ import annotations

from typing import Any

from .errors import InvalidMoneyError
from .money import Money

_EASTERN_DIGITS = "۰۱۲۳۴۵۶۷۸۹"
_LOCALES: dict[str, dict[str, Any]] = {
    "en": {"digits": None, "group": ",", "decimal": ".", "symbol_first": True},
    "fa": {"digits": _EASTERN_DIGITS, "group": "٬", "decimal": "٫", "symbol_first": False},
    "ps": {"digits": _EASTERN_DIGITS, "group": "٬", "decimal": "٫", "symbol_first": False},
}


def supported_locales() -> list[str]:
    return sorted(_LOCALES)


def _shape(text: str, digits: str | None) -> str:
    if digits is None:
        return text
    return "".join(digits[int(ch)] if ch.isdigit() else ch for ch in text)


def _group(int_part: str, sep: str) -> str:
    chunks = []
    while len(int_part) > 3:
        chunks.append(int_part[-3:])
        int_part = int_part[:-3]
    chunks.append(int_part)
    return sep.join(reversed(chunks))


def format_money(money: Money, locale: str = "en", *, show_code: bool = False) -> str:
    """Format quantized money, e.g. ``$1,234.50``, ``۱٬۲۳۴٫۵۰ ؋``."""
    key = (locale or "en").lower().split("-")[0].split("_")[0]
    if key not in _LOCALES:
        raise InvalidMoneyError(f"unsupported locale {locale!r}; use en, fa or ps")
    spec = _LOCALES[key]
    quantized = money.quantize()
    minor = money.currency_info.minor_units
    text = f"{abs(quantized.amount):.{minor}f}"
    int_part, _, frac_part = text.partition(".")
    number = _group(int_part, spec["group"])
    if minor:
        number = f"{number}{spec['decimal']}{frac_part}"
    number = _shape(number, spec["digits"])
    label = money.currency if show_code else money.currency_info.symbol
    sign = "-" if quantized.amount < 0 else ""
    if spec["symbol_first"] and not show_code:
        # Word-like symbols (Rs, CHF, د.إ) read better with a space.
        gap = " " if len(label) > 1 else ""
        return f"{sign}{label}{gap}{number}"
    return f"{sign}{number} {label}"
