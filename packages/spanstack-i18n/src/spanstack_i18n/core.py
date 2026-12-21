"""Internationalization: translator, negotiation and locale formatting.

Spanstack is global-first. The bundled locale set is English (``en``),
Spanish (``es``), French (``fr``), German (``de``), Portuguese (``pt``),
Russian (``ru``), Arabic (``ar``), Urdu (``ur``), Hindi (``hi``), Chinese
(``zh``), Japanese (``ja``), Turkish (``tr``), Dari (``fa``) and Pashto
(``ps``) — each with CLDR cardinal plural rules, digit/number/date
formatting and a starter sample catalog (see ``catalogs``). Any other
locale still works with user-supplied catalogs; formatting and plural
rules fall back to English, and RTL detection also covers Hebrew (``he``)
even though no Hebrew catalog is bundled.

    translator = Translator(catalogs={"en": {...}, "es": {...}},
                            default_locale="es", fallback_locale="en")
    translator.t("welcome", name="Ada")
    translator.t("items", count=3)                 # plural form by locale
    locale = negotiate(request.headers.get("accept-language"),
                       ["en", "es", "fr"], default="en")
    fallback_chain("es-MX")                        # ["es-mx", "es", "en"]
    format_number(1234.5, "de")                    # '1.234,50'
    format_currency(250, "EUR", "fr")              # '250,00 €'

Region/script tags resolve through a fallback chain to the base language
(``es-MX`` -> ``es`` -> fallback, ``zh-Hant-TW`` -> ``zh-hant`` -> ``zh``);
``prs``/``dari`` map to ``fa``, ``pus`` to ``ps``, ``iw`` to ``he``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping
from datetime import date, datetime
from pathlib import Path
from typing import Any

from spanstack_i18n.catalogs import SAMPLE_CATALOGS, VALIDATION_MESSAGES

__all__ = [
    "RTL_LOCALES",
    "SUPPORTED_LOCALES",
    "Translator",
    "base_locale",
    "check_catalog_completeness",
    "default_translator",
    "fallback_chain",
    "format_currency",
    "format_date",
    "format_number",
    "format_percent",
    "is_rtl",
    "make_translator_context",
    "make_translator_filter",
    "messages_for",
    "negotiate",
    "normalize_locale",
    "parse_accept_language",
    "plural_categories",
    "plural_category",
    "shape_digits",
    "text_direction",
    "translator_context",
    "unshape_digits",
    "validation_message",
]

#: Bundled locales, global-first (English default; fa/ps fully supported).
SUPPORTED_LOCALES = (
    "en",
    "es",
    "fr",
    "de",
    "pt",
    "ru",
    "ar",
    "ur",
    "hi",
    "zh",
    "ja",
    "tr",
    "fa",
    "ps",
)
#: Right-to-left base languages. ``he`` is detection-only (no bundled
#: catalog); ``prs``/``pus`` are kept for membership checks although
#: normalization maps them to ``fa``/``ps``.
RTL_LOCALES = frozenset({"ar", "ur", "fa", "ps", "he", "prs", "pus"})
_ALIASES = {
    "prs": "fa",
    "dari": "fa",
    "farsi": "fa",
    "pus": "ps",
    "pashto": "ps",
    "iw": "he",
}

# Digit sets (CLDR default numbering systems): Arabic-Indic for ar,
# Extended Arabic-Indic for ur/fa/ps. hi/zh/ja and the European locales
# use Latin digits by default in CLDR.
_ARABIC_INDIC_DIGITS = "٠١٢٣٤٥٦٧٨٩"
_EXTENDED_ARABIC_INDIC_DIGITS = "۰۱۲۳۴۵۶۷۸۹"
_DEVANAGARI_DIGITS = "०१२३४५६७८९"
_DIGIT_TABLES = {
    "ar": str.maketrans("0123456789", _ARABIC_INDIC_DIGITS),
    "ur": str.maketrans("0123456789", _EXTENDED_ARABIC_INDIC_DIGITS),
    "fa": str.maketrans("0123456789", _EXTENDED_ARABIC_INDIC_DIGITS),
    "ps": str.maketrans("0123456789", _EXTENDED_ARABIC_INDIC_DIGITS),
}
_UNSHAPE_TABLE = str.maketrans(
    _EXTENDED_ARABIC_INDIC_DIGITS + _ARABIC_INDIC_DIGITS + _DEVANAGARI_DIGITS,
    "0123456789" * 3,
)


def normalize_locale(locale: str | None) -> str:
    """``fa_AF`` -> ``fa-af``; aliases resolved (``prs`` -> ``fa``)."""
    if not locale:
        return "en"
    tag = str(locale).strip().replace("_", "-").lower()
    base, _, rest = tag.partition("-")
    base = _ALIASES.get(base, base)
    return f"{base}-{rest}" if rest else base


def base_locale(locale: str | None) -> str:
    return normalize_locale(locale).split("-")[0]


def fallback_chain(locale: str | None, *, default: str | None = "en") -> list[str]:
    """Locale fallback chain, most specific first.

    ``es-MX`` -> ``["es-mx", "es", "en"]``;
    ``zh-Hant-TW`` -> ``["zh-hant-tw", "zh-hant", "zh", "en"]``.
    ``default`` (normalized) is appended unless already present;
    pass ``default=None`` for the chain without a final fallback.
    """
    chain: list[str] = []
    if locale:
        parts = normalize_locale(locale).split("-")
        for end in range(len(parts), 0, -1):
            chain.append("-".join(parts[:end]))
    if default:
        normalized = normalize_locale(default)
        if normalized not in chain:
            chain.append(normalized)
    return chain


def is_rtl(locale: str | None) -> bool:
    """True for ar/ur/fa/ps/he (region tags and aliases included)."""
    return base_locale(locale) in RTL_LOCALES


def text_direction(locale: str | None) -> str:
    return "rtl" if is_rtl(locale) else "ltr"


def shape_digits(text: Any, locale: str | None = "fa") -> str:
    """Convert ASCII digits to the locale's digits.

    ``ar`` -> ٠-٩, ``ur``/``fa``/``ps`` -> ۰-۹; locales whose CLDR
    default numbering system is Latin (including ``hi``) are unchanged.
    """
    table = _DIGIT_TABLES.get(base_locale(locale))
    rendered = str(text)
    return rendered.translate(table) if table else rendered


def unshape_digits(text: Any) -> str:
    """Convert Arabic-Indic / Extended Arabic-Indic / Devanagari digits
    back to ASCII."""
    return str(text).translate(_UNSHAPE_TABLE)


# ---------------------------------------------------------------------------
# CLDR cardinal plural rules
# ---------------------------------------------------------------------------

_PLURAL_CATEGORIES: dict[str, tuple[str, ...]] = {
    "en": ("one", "other"),
    "es": ("one", "many", "other"),
    "fr": ("one", "many", "other"),
    "de": ("one", "other"),
    "pt": ("one", "many", "other"),
    "ru": ("one", "few", "many", "other"),
    "ar": ("zero", "one", "two", "few", "many", "other"),
    "ur": ("one", "other"),
    "hi": ("one", "other"),
    "zh": ("other",),
    "ja": ("other",),
    "tr": ("one", "other"),
    "fa": ("one", "other"),
    "ps": ("one", "other"),
}


def plural_categories(locale: str | None) -> tuple[str, ...]:
    """CLDR cardinal plural categories used by ``locale``.

    Unknown locales report the English set ``("one", "other")``.
    """
    return _PLURAL_CATEGORIES.get(base_locale(locale), ("one", "other"))


def plural_category(locale: str | None, count: float) -> str:
    """CLDR cardinal plural category for ``count`` in ``locale``.

    Covers the bundled locales: Slavic ``one``/``few``/``many`` for ru,
    the six Arabic forms (``zero``/``one``/``two``/``few``/``many``/
    ``other``), no-plural ``other``-only for zh/ja, ``one`` for 0 and 1
    in fr/pt/hi/fa, and the Romance ``many`` for exact millions in
    es/fr/pt. Non-integer counts follow the CLDR ``v`` operand as far as
    a float allows (a non-integer is treated as having visible fraction
    digits); compact/exponent forms are not distinguished.
    """
    base = base_locale(locale)
    n = abs(float(count))
    integer = n.is_integer()
    i = int(n)  # CLDR operand i: integer part

    if base in ("zh", "ja"):
        return "other"
    if base == "ar":
        if n == 0:
            return "zero"
        if n == 1:
            return "one"
        if n == 2:
            return "two"
        if integer and 3 <= i % 100 <= 10:
            return "few"
        if integer and 11 <= i % 100 <= 99:
            return "many"
        return "other"
    if base == "ru":
        if not integer:
            return "other"
        if i % 10 == 1 and i % 100 != 11:
            return "one"
        if 2 <= i % 10 <= 4 and not 12 <= i % 100 <= 14:
            return "few"
        if i % 10 == 0 or 5 <= i % 10 <= 9 or 11 <= i % 100 <= 14:
            return "many"
        return "other"
    if base in ("fr", "pt", "hi", "fa"):
        # CLDR one: i = 0,1 (fr/pt); i = 0 or n = 1 (hi/fa).
        if i in (0, 1) if base in ("fr", "pt") else (i == 0 or n == 1):
            return "one"
        if base in ("fr", "pt") and integer and i != 0 and i % 1_000_000 == 0:
            return "many"
        return "other"
    if base == "es":
        if n == 1:
            return "one"
        if integer and i != 0 and i % 1_000_000 == 0:
            return "many"
        return "other"
    # en, de, tr, ur, ps and unknown locales: one iff count == 1.
    return "one" if n == 1 else "other"


class _SafeFormat(dict):  # type: ignore[type-arg]
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def _interpolate(template: str, params: Mapping[str, Any]) -> str:
    try:
        return template.format_map(_SafeFormat(params))
    except (ValueError, IndexError):
        return template


_PLURAL_KEYS = {"zero", "one", "two", "few", "many", "other"}


def _flatten(catalog: Mapping[str, Any], prefix: str = "") -> dict[str, Any]:
    """Flatten nested catalogs: {"a": {"b": "x"}} -> {"a.b": "x"}.
    Plural dicts (keys subset of CLDR categories) are kept as values."""
    out: dict[str, Any] = {}
    for key, value in catalog.items():
        full = f"{prefix}{key}"
        if isinstance(value, Mapping) and not (value and set(value) <= _PLURAL_KEYS):
            out.update(_flatten(value, f"{full}."))
        else:
            out[full] = value
    return out


class Translator:
    """Message translator over dict/JSON catalogs with fallback locale."""

    def __init__(
        self,
        catalogs: Mapping[str, Mapping[str, Any]] | None = None,
        *,
        default_locale: str = "en",
        fallback_locale: str | None = "en",
        locale: str | None = None,
    ) -> None:
        self.default_locale = normalize_locale(default_locale)
        self.fallback_locale = normalize_locale(fallback_locale) if fallback_locale else None
        self.locale = normalize_locale(locale) if locale else self.default_locale
        self._catalogs: dict[str, dict[str, Any]] = {}
        for loc, catalog in (catalogs or {}).items():
            self.add_catalog(loc, catalog)

    # -- catalog management ---------------------------------------------
    def add_catalog(self, locale: str, catalog: Mapping[str, Any]) -> None:
        """Add/merge a dict catalog (nested dicts flatten to dotted keys)."""
        key = normalize_locale(locale)
        self._catalogs.setdefault(key, {}).update(_flatten(catalog))

    def load_json(self, locale: str, source: str | Path) -> None:
        """Load a JSON catalog from a path or a JSON string."""
        if isinstance(source, Path) or (
            str(source).endswith(".json") and Path(str(source)).exists()
        ):
            text = Path(source).read_text(encoding="utf-8")
        else:
            text = str(source)
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError("JSON catalog must be an object")
        self.add_catalog(locale, data)

    @classmethod
    def from_directory(cls, directory: str | Path, **kwargs: Any) -> Translator:
        """Load ``<locale>.json`` files from a directory."""
        translator = cls(**kwargs)
        for path in sorted(Path(directory).glob("*.json")):
            translator.load_json(path.stem, path)
        return translator

    @property
    def available_locales(self) -> list[str]:
        return sorted(self._catalogs)

    @property
    def catalogs(self) -> dict[str, dict[str, Any]]:
        """Loaded catalogs by locale (flattened keys; shallow copies)."""
        return {locale: dict(catalog) for locale, catalog in self._catalogs.items()}

    def with_locale(self, locale: str) -> Translator:
        """A view of this translator bound to ``locale`` (shared catalogs)."""
        clone = Translator(
            default_locale=self.default_locale,
            fallback_locale=self.fallback_locale,
            locale=locale,
        )
        clone._catalogs = self._catalogs
        return clone

    def check_completeness(self, reference_locale: str = "en") -> dict[str, dict[str, Any]]:
        """Catalog completeness report; see :func:`check_catalog_completeness`."""
        return check_catalog_completeness(self._catalogs, reference_locale)

    # -- translation ------------------------------------------------------
    def _lookup_chain(self, locale: str | None) -> list[str]:
        chain = fallback_chain(locale or self.locale, default=None)
        if self.fallback_locale:
            for tag in fallback_chain(self.fallback_locale, default=None):
                if tag not in chain:
                    chain.append(tag)
        return chain

    def _find(self, key: str, locale: str | None, count: float | None) -> tuple[Any, str] | None:
        for tag in self._lookup_chain(locale):
            catalog = self._catalogs.get(tag)
            if not catalog:
                continue
            if count is not None:
                category = plural_category(tag, count)
                for candidate in (f"{key}.{category}", f"{key}.other"):
                    if candidate in catalog:
                        return catalog[candidate], tag
            if key in catalog:
                return catalog[key], tag
        return None

    def translate(
        self,
        key: str,
        *,
        locale: str | None = None,
        count: float | None = None,
        default: str | None = None,
        **params: Any,
    ) -> str:
        """Translate ``key`` with ``{name}`` interpolation and plurals.

        Lookup follows the fallback chain (``es-MX`` -> ``es`` ->
        fallback locale). Missing keys fall back to ``default``, then
        the key itself. Unknown placeholders are left untouched.
        ``count`` is available as ``{count}`` and selects the plural
        form; a plural dict missing the selected category falls back to
        its ``other`` form. ``[one, other]`` list values remain supported
        for two-form languages; use dicts for ru/ar-style plurals.
        """
        found = self._find(key, locale, count)
        if found is None:
            template = default if default is not None else key
            found_locale = locale or self.locale
        else:
            template, found_locale = found
        if isinstance(template, Mapping):
            category = plural_category(found_locale, count if count is not None else 0)
            template = (
                template.get(category)
                or template.get("other")
                or next(iter(template.values()), key)
            )
        elif isinstance(template, (list, tuple)):
            category = plural_category(found_locale, count if count is not None else 0)
            template = (
                template[0]
                if category == "one" and template
                else (template[-1] if template else key)
            )
        values = dict(params)
        if count is not None:
            values.setdefault("count", count)
        return _interpolate(str(template), values)

    # Familiar aliases.
    t = translate
    gettext = translate

    def ngettext(self, key: str, count: float, *, locale: str | None = None, **params: Any) -> str:
        return self.translate(key, locale=locale, count=count, **params)

    def has(self, key: str, locale: str | None = None) -> bool:
        return self._find(key, locale, None) is not None


def default_translator(locale: str = "en") -> Translator:
    """Translator preloaded with the bundled starter sample catalogs
    (14 locales; see ``SAMPLE_CATALOG_NOTE``)."""
    return Translator(SAMPLE_CATALOGS, default_locale="en", locale=locale)


# ---------------------------------------------------------------------------
# Catalog completeness
# ---------------------------------------------------------------------------

_PLACEHOLDER_RE = re.compile(r"\{(\w+)\}")


def _placeholders(value: Any) -> set[str]:
    if isinstance(value, Mapping):
        found: set[str] = set()
        for form in value.values():
            found |= _placeholders(form)
        return found
    if isinstance(value, (list, tuple)):
        found = set()
        for form in value:
            found |= _placeholders(form)
        return found
    return set(_PLACEHOLDER_RE.findall(str(value)))


def check_catalog_completeness(
    catalogs: Mapping[str, Mapping[str, Any]],
    reference_locale: str = "en",
) -> dict[str, dict[str, Any]]:
    """Check every catalog against a reference catalog.

    Returns ``{locale: report}`` where each report has ``missing`` and
    ``extra`` key lists, ``missing_plural_forms`` (``{key: [category,
    ...]}`` for plural keys lacking a form the locale's CLDR rules use;
    a plain string counts as covering only ``other``),
    ``placeholder_mismatches`` (``{key: {"expected": [...], "actual":
    [...]}}``, compared across all plural forms), ``coverage`` (fraction
    of reference keys present) and ``complete`` (no missing keys, plural
    forms or placeholder mismatches; extra keys do not affect it).
    """
    normalized = {normalize_locale(loc): _flatten(cat) for loc, cat in catalogs.items()}
    reference_key = normalize_locale(reference_locale)
    if reference_key not in normalized:
        raise ValueError(f"reference locale {reference_locale!r} not in catalogs")
    reference = normalized[reference_key]
    report: dict[str, dict[str, Any]] = {}
    for locale, catalog in normalized.items():
        missing = sorted(set(reference) - set(catalog))
        extra = sorted(set(catalog) - set(reference))
        missing_plural_forms: dict[str, list[str]] = {}
        placeholder_mismatches: dict[str, dict[str, list[str]]] = {}
        for key in sorted(set(reference) & set(catalog)):
            expected_value, actual_value = reference[key], catalog[key]
            if isinstance(expected_value, Mapping) or isinstance(actual_value, Mapping):
                present = set(actual_value) if isinstance(actual_value, Mapping) else {"other"}
                lacking = [c for c in plural_categories(locale) if c not in present]
                if lacking:
                    missing_plural_forms[key] = lacking
            expected_ph, actual_ph = _placeholders(expected_value), _placeholders(actual_value)
            if expected_ph != actual_ph:
                placeholder_mismatches[key] = {
                    "expected": sorted(expected_ph),
                    "actual": sorted(actual_ph),
                }
        report[locale] = {
            "missing": missing,
            "extra": extra,
            "missing_plural_forms": missing_plural_forms,
            "placeholder_mismatches": placeholder_mismatches,
            "coverage": (len(reference) - len(missing)) / len(reference) if reference else 1.0,
            "complete": not missing and not missing_plural_forms and not placeholder_mismatches,
        }
    return report


# ---------------------------------------------------------------------------
# Accept-Language negotiation
# ---------------------------------------------------------------------------


def parse_accept_language(header: str | None) -> list[tuple[str, float]]:
    """Parse an Accept-Language header into ``[(tag, q), ...]`` sorted by
    descending quality (stable for ties); q=0 and malformed entries drop."""
    if not header:
        return []
    entries: list[tuple[str, float, int]] = []
    for index, part in enumerate(str(header).split(",")):
        part = part.strip()
        if not part:
            continue
        tag, _, params = part.partition(";")
        tag = tag.strip()
        if not tag:
            continue
        quality = 1.0
        valid = True
        for param in params.split(";"):
            param = param.strip()
            if param.startswith("q="):
                try:
                    quality = float(param[2:])
                except ValueError:
                    valid = False
        if not valid or quality <= 0:
            continue
        entries.append((tag if tag == "*" else normalize_locale(tag), quality, index))
    entries.sort(key=lambda item: (-item[1], item[2]))
    return [(tag, quality) for tag, quality, _ in entries]


def negotiate(
    header_or_tags: str | Iterable[str] | None,
    available: Iterable[str],
    *,
    default: str | None = None,
) -> str | None:
    """Pick the best available locale for an Accept-Language header (or a
    preference list).

    Each preference is tried through its fallback chain first
    (``es-MX`` -> ``es-mx`` -> ``es``; ``zh-Hant-TW`` -> ``zh-hant`` ->
    ``zh``), then by base-language match against regional variants in
    ``available`` (``es`` matches ``es-mx``). ``*`` selects ``default``
    or the first available; no match returns ``default`` (or ``None``).
    """
    available_list = [normalize_locale(tag) for tag in available]
    if not available_list:
        return default
    if isinstance(header_or_tags, str) or header_or_tags is None:
        preferences = [tag for tag, _q in parse_accept_language(header_or_tags)]
    else:
        preferences = [tag if tag == "*" else normalize_locale(tag) for tag in header_or_tags]
    for preference in preferences:
        if preference == "*":
            return normalize_locale(default) if default else available_list[0]
        for tag in fallback_chain(preference, default=None):
            if tag in available_list:
                return tag
        base = base_locale(preference)
        for candidate in available_list:
            if base_locale(candidate) == base:
                return candidate
    return normalize_locale(default) if default else None


# ---------------------------------------------------------------------------
# Number / currency / date formatting (14 bundled locales)
# ---------------------------------------------------------------------------

# (thousands separator, decimal point) per CLDR defaults.
_SEPARATORS = {
    "en": (",", "."),
    "es": (".", ","),
    "fr": ("\u202f", ","),  # narrow no-break space
    "de": (".", ","),
    "pt": (".", ","),
    "ru": ("\u00a0", ","),  # no-break space
    "ar": ("٬", "٫"),  # Arabic thousands / decimal separators
    "ur": ("٬", "٫"),
    "hi": (",", "."),
    "zh": (",", "."),
    "ja": (",", "."),
    "tr": (".", ","),
    "fa": ("٬", "٫"),
    "ps": ("٬", "٫"),
}
# Region variants whose separators differ from the base language.
_SEPARATOR_OVERRIDES = {
    "es-mx": (",", "."),
    "es-419": (",", "."),
    "es-us": (",", "."),
}
_CURRENCY_SYMBOLS = {
    "USD": "$",
    "EUR": "€",
    "GBP": "£",
    "JPY": "¥",
    "CNY": "¥",
    "INR": "₹",
    "RUB": "₽",
    "BRL": "R$",
    "TRY": "₺",
    "KRW": "₩",
    "PKR": "₨",
    "AFN": "؋",
    "AED": "د.إ",
    "SAR": "ر.س",
}
# Locales that put the currency symbol before the amount (CLDR); the rest
# put it after, separated by a space.
_CURRENCY_PREFIX_LOCALES = frozenset({"en", "ja", "zh", "hi"})


def _group_integer(digits: str, base: str) -> str:
    """Insert thousands separators; ``hi`` uses Indian (lakh) grouping:
    last three digits, then pairs (``1234567`` -> ``12,34,567``)."""
    thousands = _SEPARATORS.get(base, _SEPARATORS["en"])[0]
    if len(digits) <= 3:
        return digits
    if base == "hi":
        head, tail = digits[:-3], digits[-3:]
        parts = []
        while len(head) > 2:
            parts.append(head[-2:])
            head = head[:-2]
        if head:
            parts.append(head)
        return thousands.join([*reversed(parts), tail])
    parts = []
    while len(digits) > 3:
        parts.append(digits[-3:])
        digits = digits[:-3]
    parts.append(digits)
    return thousands.join(reversed(parts))


def format_number(
    value: float,
    locale: str | None = "en",
    *,
    decimals: int | None = None,
    grouping: bool = True,
) -> str:
    """Locale-formatted number: separators, digit shaping (ar/ur/fa/ps)
    and Indian grouping for ``hi``. Region tags use the base language's
    format, except ``es-MX``/``es-419``/``es-US`` separators."""
    base = base_locale(locale)
    thousands, decimal_point = _SEPARATOR_OVERRIDES.get(
        normalize_locale(locale), _SEPARATORS.get(base, _SEPARATORS["en"])
    )
    if decimals is None:
        decimals = 0 if float(value).is_integer() else 2
    rendered = f"{abs(float(value)):.{decimals}f}"
    integer_part, _, fraction_part = rendered.partition(".")
    if grouping:
        if thousands == _SEPARATORS.get(base, _SEPARATORS["en"])[0]:
            integer_part = _group_integer(integer_part, base)
        else:  # separator override (es-MX family): plain 3-grouping
            integer_part = _group_integer(integer_part, "en").replace(",", thousands)
    rendered = integer_part + (decimal_point + fraction_part if fraction_part else "")
    rendered = shape_digits(rendered, base)
    return f"-{rendered}" if value < 0 else rendered


def format_percent(value: float, locale: str | None = "en", *, decimals: int = 0) -> str:
    """``0.25`` -> ``25%`` (en), ``25 %`` (fr/de/es/ru), ``%25`` (tr),
    ``٢٥٪`` (ar), ``۲۵٪`` (fa/ps/ur). Value is a fraction."""
    base = base_locale(locale)
    number = format_number(value * 100, locale, decimals=decimals)
    if base == "tr":
        return f"%{number}"
    if base in ("ar", "ur", "fa", "ps"):
        return f"{number}٪"
    if base == "fr":
        return f"{number}\u202f%"
    if base in ("de", "es", "ru"):
        return f"{number}\u00a0%"
    return f"{number}%"


def format_currency(
    value: float,
    currency: str = "USD",
    locale: str | None = "en",
    *,
    decimals: int = 2,
) -> str:
    """Currency amount with locale symbol placement: prefix for
    en/ja/zh/hi (``$1,234.50``), suffix elsewhere (``1.234,50 €``).
    Unknown currencies render as their ISO code."""
    base = base_locale(locale)
    code = currency.upper()
    symbol = _CURRENCY_SYMBOLS.get(code, code)
    number = format_number(abs(value), locale, decimals=decimals)
    if base in _CURRENCY_PREFIX_LOCALES:
        rendered = f"{code} {number}" if symbol == code else f"{symbol}{number}"
    else:
        rendered = f"{number} {symbol}"
    return f"-{rendered}" if value < 0 else rendered


_MONTHS = {
    "en": [
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    ],
    "es": [
        "enero",
        "febrero",
        "marzo",
        "abril",
        "mayo",
        "junio",
        "julio",
        "agosto",
        "septiembre",
        "octubre",
        "noviembre",
        "diciembre",
    ],
    "fr": [
        "janvier",
        "février",
        "mars",
        "avril",
        "mai",
        "juin",
        "juillet",
        "août",
        "septembre",
        "octobre",
        "novembre",
        "décembre",
    ],
    "de": [
        "Januar",
        "Februar",
        "März",
        "April",
        "Mai",
        "Juni",
        "Juli",
        "August",
        "September",
        "Oktober",
        "November",
        "Dezember",
    ],
    "pt": [
        "janeiro",
        "fevereiro",
        "março",
        "abril",
        "maio",
        "junho",
        "julho",
        "agosto",
        "setembro",
        "outubro",
        "novembro",
        "dezembro",
    ],
    # Russian month names in the genitive, as used after a day number.
    "ru": [
        "января",
        "февраля",
        "марта",
        "апреля",
        "мая",
        "июня",
        "июля",
        "августа",
        "сентября",
        "октября",
        "ноября",
        "декабря",
    ],
    # Gregorian month names as used in Arabic / Urdu / Dari / Pashto.
    "ar": [
        "يناير",
        "فبراير",
        "مارس",
        "أبريل",
        "مايو",
        "يونيو",
        "يوليو",
        "أغسطس",
        "سبتمبر",
        "أكتوبر",
        "نوفمبر",
        "ديسمبر",
    ],
    "ur": [
        "جنوری",
        "فروری",
        "مارچ",
        "اپریل",
        "مئی",
        "جون",
        "جولائی",
        "اگست",
        "ستمبر",
        "اکتوبر",
        "نومبر",
        "دسمبر",
    ],
    "hi": [
        "जनवरी",
        "फ़रवरी",
        "मार्च",
        "अप्रैल",
        "मई",
        "जून",
        "जुलाई",
        "अगस्त",
        "सितंबर",
        "अक्टूबर",
        "नवंबर",
        "दिसंबर",
    ],
    "zh": [f"{month}月" for month in range(1, 13)],
    "ja": [f"{month}月" for month in range(1, 13)],
    "tr": [
        "Ocak",
        "Şubat",
        "Mart",
        "Nisan",
        "Mayıs",
        "Haziran",
        "Temmuz",
        "Ağustos",
        "Eylül",
        "Ekim",
        "Kasım",
        "Aralık",
    ],
    "fa": [
        "جنوری",
        "فبروری",
        "مارچ",
        "اپریل",
        "می",
        "جون",
        "جولای",
        "اگست",
        "سپتمبر",
        "اکتوبر",
        "نومبر",
        "دسمبر",
    ],
    "ps": [
        "جنوري",
        "فبروري",
        "مارچ",
        "اپرېل",
        "مې",
        "جون",
        "جولای",
        "اګست",
        "سپتمبر",
        "اکتوبر",
        "نومبر",
        "ډسمبر",
    ],
}
# Monday-first weekday names.
_WEEKDAYS = {
    "en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
    "es": ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"],
    "fr": ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"],
    "de": ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"],
    "pt": [
        "segunda-feira",
        "terça-feira",
        "quarta-feira",
        "quinta-feira",
        "sexta-feira",
        "sábado",
        "domingo",
    ],
    "ru": [
        "понедельник",
        "вторник",
        "среда",
        "четверг",
        "пятница",
        "суббота",
        "воскресенье",
    ],
    "ar": ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"],
    "ur": ["پیر", "منگل", "بدھ", "جمعرات", "جمعہ", "ہفتہ", "اتوار"],
    "hi": ["सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"],
    "zh": ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"],
    "ja": ["月曜日", "火曜日", "水曜日", "木曜日", "金曜日", "土曜日", "日曜日"],
    "tr": ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"],
    "fa": ["دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه", "یکشنبه"],
    "ps": ["دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه", "یکشنبه"],
}
# Short-date templates; {y} year, {m}/{d} plain, {mm}/{dd} zero-padded.
_SHORT_DATE = {
    "en": "{m}/{d}/{y}",
    "es": "{d}/{m}/{y}",
    "fr": "{dd}/{mm}/{y}",
    "de": "{dd}.{mm}.{y}",
    "pt": "{dd}/{mm}/{y}",
    "ru": "{dd}.{mm}.{y}",
    "ar": "{d}/{m}/{y}",
    "ur": "{d}/{m}/{y}",
    "hi": "{dd}/{mm}/{y}",
    "zh": "{y}/{m}/{d}",
    "ja": "{y}/{m}/{d}",
    "tr": "{d}.{mm}.{y}",
    "fa": "{y}/{m}/{d}",
    "ps": "{y}/{m}/{d}",
}


def _format_medium_date(base: str, value: date) -> str:
    month_name = _MONTHS.get(base, _MONTHS["en"])[value.month - 1]
    if base == "en":
        return f"{month_name} {value.day}, {value.year}"
    if base in ("es", "pt"):
        return f"{value.day} de {month_name} de {value.year}"
    if base == "de":
        return f"{value.day}. {month_name} {value.year}"
    if base in ("zh", "ja"):
        return f"{value.year}年{value.month}月{value.day}日"
    # fr, ru, ar, ur, hi, tr, fa, ps and unknown locales.
    return f"{value.day} {month_name} {value.year}"


def format_date(
    value: date | datetime | str,
    locale: str | None = "en",
    *,
    style: str = "medium",
) -> str:
    """Format a date (Gregorian calendar; no Jalali/Hijri conversion).

    Styles: ``iso`` (YYYY-MM-DD, ASCII digits), ``short``, ``medium``,
    ``long`` (with weekday). Month/weekday names, field order and digit
    shaping follow the locale (ar/ur/fa/ps digits are shaped).
    """
    if isinstance(value, str):
        value = date.fromisoformat(value[:10])
    if isinstance(value, datetime):
        value = value.date()
    base = base_locale(locale)
    if style == "iso":
        return value.isoformat()
    if style == "short":
        template = _SHORT_DATE.get(base, _SHORT_DATE["en"])
        rendered = template.format(
            y=value.year,
            m=value.month,
            d=value.day,
            mm=f"{value.month:02d}",
            dd=f"{value.day:02d}",
        )
        return shape_digits(rendered, base)
    rendered = _format_medium_date(base, value)
    if style == "long":
        weekday = _WEEKDAYS.get(base, _WEEKDAYS["en"])[value.weekday()]
        if base == "fr":
            rendered = f"{weekday} {rendered}"
        elif base == "tr":
            rendered = f"{rendered} {weekday}"
        elif base == "zh":
            rendered = f"{rendered}{weekday}"
        elif base == "ja":
            rendered = f"{rendered}（{weekday}）"
        elif base in ("ar", "ur", "fa", "ps"):
            rendered = f"{weekday}، {rendered}"
        else:
            rendered = f"{weekday}, {rendered}"
    return shape_digits(rendered, base)


# ---------------------------------------------------------------------------
# Template + validation integration
# ---------------------------------------------------------------------------


def make_translator_filter(translator: Translator, locale: str | None = None) -> Callable[..., str]:
    """Template filter: ``{{ "welcome" | t(name="Ada") }}``.

    Register as e.g. ``Environment(filters={"t": make_translator_filter(tr, "es")})``.
    """

    def translate_filter(key: str, **params: Any) -> str:
        count = params.pop("count", None)
        return translator.translate(key, locale=locale, count=count, **params)

    return translate_filter


def make_translator_context(translator: Translator, locale: str | None = None) -> dict[str, Any]:
    """Template context helpers: ``t``/``_``, ``locale``, ``dir`` and
    number/date/currency formatters bound to the locale."""
    resolved = normalize_locale(locale) if locale else translator.locale

    def translate(key: str, **params: Any) -> str:
        count = params.pop("count", None)
        return translator.translate(key, locale=resolved, count=count, **params)

    return {
        "t": translate,
        "_": translate,
        "locale": resolved,
        "dir": text_direction(resolved),
        "format_number": lambda v, **kw: format_number(v, resolved, **kw),
        "format_currency": lambda v, currency="USD", **kw: format_currency(
            v, currency, resolved, **kw
        ),
        "format_date": lambda v, **kw: format_date(v, resolved, **kw),
    }


translator_context = make_translator_context


def messages_for(locale: str | None = "en") -> dict[str, str]:
    """Validation message catalog for ``locale``.

    The fallback chain applies (``es-MX`` -> ``es``; unsupported locales
    fall back to English). Prefers ``spanstack_validation.messages``
    when that package is installed so the two never drift; otherwise
    the bundled mirror.
    """
    catalogs: Mapping[str, Mapping[str, str]] = VALIDATION_MESSAGES
    try:
        from spanstack_validation.messages import MESSAGES

        catalogs = MESSAGES
    except ImportError:
        pass
    for tag in fallback_chain(locale):
        if tag in catalogs:
            return dict(catalogs[tag])
    return dict(catalogs["en"])


def validation_message(locale: str | None, key: str, field: str = "", **params: Any) -> str:
    """One formatted validation message, e.g.
    ``validation_message("es", "required", field="Nombre")``."""
    template = messages_for(locale).get(key) or messages_for("en").get(key, key)
    return _interpolate(template, {"field": field, **params})
