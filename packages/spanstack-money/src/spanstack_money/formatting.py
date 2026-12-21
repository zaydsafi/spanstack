"""Locale formatting for Money: 14 built-in language locales.

Supported base languages: ``en es fr de pt ru ar ur hi zh ja tr fa ps``.
Region/script subtags are ignored (``fa-AF`` and ``en-US`` use the ``fa`` /
``en`` rules), so this is a small built-in table, not full CLDR: regional
variants that differ from the base language (e.g. ``es-MX`` symbol-first,
``en-IN`` lakh grouping, ``ar-SA`` Latin digits) are NOT distinguished.

Per-locale choices (grouping / decimal separator, symbol placement,
digit shaping):

- ``en``/``zh``/``ja``: ``,`` / ``.``, symbol first, Latin digits.
- ``hi``: ``,`` / ``.``, symbol first, Latin digits (CLDR default for
  Hindi), but Indian (lakh) grouping: ``₹12,34,567.89``.
- ``es``/``de``: ``.`` / ``,``, symbol after the amount.
- ``pt``: ``.`` / ``,``, symbol first (Brazilian style: ``R$ 1.234,50``).
- ``fr``: narrow no-break space (U+202F) / ``,``, symbol after.
- ``ru``: no-break space (U+00A0) / ``,``, symbol after.
- ``tr``: ``.`` / ``,``, symbol first (``₺1.234,50``).
- ``ar``: Arabic-Indic digits (٠١٢٣٤٥٦٧٨٩), ``٬`` / ``٫``, symbol after.
- ``ur``: Eastern Arabic digits (۰۱۲۳۴۵۶۷۸۹), ``٬`` / ``٫``, symbol
  after, Indian (lakh) grouping as used in Pakistan.
- ``fa``/``ps``: Eastern Arabic digits, ``٬`` / ``٫``, symbol after
  (unchanged from earlier versions).
"""

from __future__ import annotations

from dataclasses import dataclass

from .errors import InvalidMoneyError
from .money import Money

_EASTERN_DIGITS = "۰۱۲۳۴۵۶۷۸۹"  # U+06F0..U+06F9 (fa/ps/ur)
_ARABIC_INDIC_DIGITS = "٠١٢٣٤٥٦٧٨٩"  # U+0660..U+0669 (ar)


@dataclass(frozen=True)
class _LocaleSpec:
    group: str
    decimal: str
    symbol_first: bool
    digits: str | None = None  # None = Latin digits
    indian_grouping: bool = False


_LOCALES: dict[str, _LocaleSpec] = {
    "en": _LocaleSpec(",", ".", True),
    "es": _LocaleSpec(".", ",", False),
    "fr": _LocaleSpec("\u202f", ",", False),  # narrow no-break space
    "de": _LocaleSpec(".", ",", False),
    "pt": _LocaleSpec(".", ",", True),
    "ru": _LocaleSpec("\u00a0", ",", False),  # no-break space
    "ar": _LocaleSpec("٬", "٫", False, _ARABIC_INDIC_DIGITS),
    "ur": _LocaleSpec("٬", "٫", False, _EASTERN_DIGITS, indian_grouping=True),
    "hi": _LocaleSpec(",", ".", True, indian_grouping=True),
    "zh": _LocaleSpec(",", ".", True),
    "ja": _LocaleSpec(",", ".", True),
    "tr": _LocaleSpec(".", ",", True),
    "fa": _LocaleSpec("٬", "٫", False, _EASTERN_DIGITS),
    "ps": _LocaleSpec("٬", "٫", False, _EASTERN_DIGITS),
}


def supported_locales() -> list[str]:
    return sorted(_LOCALES)


def _shape(text: str, digits: str | None) -> str:
    if digits is None:
        return text
    return "".join(digits[int(ch)] if ch.isdigit() else ch for ch in text)


def _group(int_part: str, sep: str, *, indian: bool = False) -> str:
    if indian and len(int_part) > 3:
        # Lakh grouping: last three digits, then pairs (12,34,567).
        head, tail = int_part[:-3], int_part[-3:]
        chunks = []
        while len(head) > 2:
            chunks.append(head[-2:])
            head = head[:-2]
        chunks.append(head)
        return sep.join([*reversed(chunks), tail])
    chunks = []
    while len(int_part) > 3:
        chunks.append(int_part[-3:])
        int_part = int_part[:-3]
    chunks.append(int_part)
    return sep.join(reversed(chunks))


def format_money(money: Money, locale: str = "en", *, show_code: bool = False) -> str:
    """Format quantized money, e.g. ``$1,234.50``, ``1.234,50 €`` (de),
    ``۱٬۲۳۴٫۵۰ ؋`` (fa/ps). ``show_code`` always puts the ISO code after
    the amount, whatever the locale."""
    key = (locale or "en").lower().split("-")[0].split("_")[0]
    spec = _LOCALES.get(key)
    if spec is None:
        raise InvalidMoneyError(
            f"unsupported locale {locale!r}; supported: {', '.join(supported_locales())}"
        )
    quantized = money.quantize()
    minor = money.currency_info.minor_units
    text = f"{abs(quantized.amount):.{minor}f}"
    int_part, _, frac_part = text.partition(".")
    number = _group(int_part, spec.group, indian=spec.indian_grouping)
    if minor:
        number = f"{number}{spec.decimal}{frac_part}"
    number = _shape(number, spec.digits)
    label = money.currency if show_code else money.currency_info.symbol
    sign = "-" if quantized.amount < 0 else ""
    if spec.symbol_first and not show_code:
        # Word-like symbols (Rs, CHF, د.إ) read better with a space.
        gap = " " if len(label) > 1 else ""
        return f"{sign}{label}{gap}{number}"
    return f"{sign}{number} {label}"
