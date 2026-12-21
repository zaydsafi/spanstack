"""Internationalization: translator, negotiation and locale formatting.

    translator = Translator(catalogs={"en": {...}, "fa": {...}},
                            default_locale="fa", fallback_locale="en")
    translator.t("welcome", name="Ada")
    translator.t("items", count=3)                 # plural form by locale
    locale = negotiate(request.headers.get("accept-language"), ["en", "fa", "ps"])
    format_number(1234.5, "fa")                    # '۱٬۲۳۴٫۵'
    format_currency(250, "AFN", "ps")

Locales: ``en`` (English), ``fa`` (Dari), ``ps`` (Pashto) are fully
supported for plurals/formatting; other locales fall back to English
rules with their own catalogs. Region tags (``fa-AF``) resolve to the
base language; ``prs``/``dari`` map to ``fa``, ``pus`` to ``ps``.
"""

from __future__ import annotations

import json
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
    "default_translator",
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
    "plural_category",
    "shape_digits",
    "text_direction",
    "translator_context",
    "unshape_digits",
    "validation_message",
]

SUPPORTED_LOCALES = ("en", "fa", "ps")
RTL_LOCALES = frozenset({"fa", "ps", "ar", "ur", "he", "prs", "pus"})
_ALIASES = {"prs": "fa", "dari": "fa", "pus": "ps", "pashto": "ps", "farsi": "fa"}

# Extended Arabic-Indic digits used by Dari and Pashto.
_FA_PS_DIGITS = "۰۱۲۳۴۵۶۷۸۹"
_DIGIT_TABLES = {
    "fa": str.maketrans("0123456789", _FA_PS_DIGITS),
    "ps": str.maketrans("0123456789", _FA_PS_DIGITS),
}
_UNSHAPE_TABLE = str.maketrans(_FA_PS_DIGITS + "٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def normalize_locale(locale: str | None) -> str:
    """``fa_AF`` -> ``fa-af``; aliases resolved (``prs`` -> ``fa``)."""
    if not locale:
        return "en"
    tag = str(locale).strip().replace("_", "-").lower()
    base, _, region = tag.partition("-")
    base = _ALIASES.get(base, base)
    return f"{base}-{region}" if region else base


def base_locale(locale: str | None) -> str:
    return normalize_locale(locale).split("-")[0]


def is_rtl(locale: str | None) -> bool:
    return base_locale(locale) in RTL_LOCALES


def text_direction(locale: str | None) -> str:
    return "rtl" if is_rtl(locale) else "ltr"


def shape_digits(text: Any, locale: str | None = "fa") -> str:
    """Convert ASCII digits to the locale's digits (fa/ps: ۰-۹)."""
    table = _DIGIT_TABLES.get(base_locale(locale))
    rendered = str(text)
    return rendered.translate(table) if table else rendered


def unshape_digits(text: Any) -> str:
    """Convert fa/ps (and Arabic-Indic) digits back to ASCII."""
    return str(text).translate(_UNSHAPE_TABLE)


def plural_category(locale: str | None, count: float) -> str:
    """CLDR plural category for en/fa/ps (``one`` / ``other``).

    en: one iff count == 1. fa: one iff count in {0, 1}. ps: one iff 1.
    """
    base = base_locale(locale)
    if base == "fa":
        return "one" if count in (0, 1) else "other"
    return "one" if count == 1 else "other"


class _SafeFormat(dict):  # type: ignore[type-arg]
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def _interpolate(template: str, params: Mapping[str, Any]) -> str:
    try:
        return template.format_map(_SafeFormat(params))
    except (ValueError, IndexError):
        return template


def _flatten(catalog: Mapping[str, Any], prefix: str = "") -> dict[str, Any]:
    """Flatten nested catalogs: {"a": {"b": "x"}} -> {"a.b": "x"}.
    Plural dicts (keys subset of CLDR categories) are kept as values."""
    plural_keys = {"zero", "one", "two", "few", "many", "other"}
    out: dict[str, Any] = {}
    for key, value in catalog.items():
        full = f"{prefix}{key}"
        if isinstance(value, Mapping) and not (value and set(value) <= plural_keys):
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

    def with_locale(self, locale: str) -> Translator:
        """A view of this translator bound to ``locale`` (shared catalogs)."""
        clone = Translator(
            default_locale=self.default_locale,
            fallback_locale=self.fallback_locale,
            locale=locale,
        )
        clone._catalogs = self._catalogs
        return clone

    # -- translation ------------------------------------------------------
    def _lookup_chain(self, locale: str | None) -> list[str]:
        chain: list[str] = []
        for candidate in (locale or self.locale, self.fallback_locale):
            if candidate:
                for tag in (normalize_locale(candidate), base_locale(candidate)):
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

        Missing keys fall back to ``fallback_locale``, then ``default``,
        then the key itself. Unknown placeholders are left untouched.
        ``count`` is available as ``{count}`` and selects the plural form.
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
    """Translator preloaded with the bundled en/fa/ps sample catalogs."""
    return Translator(SAMPLE_CATALOGS, default_locale="en", locale=locale)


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
    preference list). Exact tag wins, then base-language match; ``*``
    selects ``default`` or the first available."""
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
        if preference in available_list:
            return preference
        base = base_locale(preference)
        for candidate in available_list:
            if base_locale(candidate) == base:
                return candidate
    return normalize_locale(default) if default else None


# ---------------------------------------------------------------------------
# Number / currency / date formatting (en/fa/ps)
# ---------------------------------------------------------------------------

_SEPARATORS = {
    "en": (",", "."),
    "fa": ("٬", "٫"),  # Arabic thousands / decimal separators
    "ps": ("٬", "٫"),
}
_CURRENCY_SYMBOLS = {"USD": "$", "EUR": "€", "GBP": "£", "AFN": "؋"}


def format_number(
    value: float,
    locale: str | None = "en",
    *,
    decimals: int | None = None,
    grouping: bool = True,
) -> str:
    """Locale-formatted number with digit shaping for fa/ps."""
    base = base_locale(locale)
    thousands, decimal_point = _SEPARATORS.get(base, _SEPARATORS["en"])
    if decimals is None:
        decimals = 0 if float(value).is_integer() else 2
    rendered = (
        f"{abs(float(value)):,.{decimals}f}" if grouping else (f"{abs(float(value)):.{decimals}f}")
    )
    rendered = rendered.replace(",", "\0").replace(".", decimal_point)
    rendered = rendered.replace("\0", thousands)
    rendered = shape_digits(rendered, base)
    return f"-{rendered}" if value < 0 else rendered


def format_percent(value: float, locale: str | None = "en", *, decimals: int = 0) -> str:
    """``0.25`` -> ``25%`` / ``۲۵٪``. Value is a fraction."""
    base = base_locale(locale)
    number = format_number(value * 100, base, decimals=decimals)
    return f"{number}٪" if base in ("fa", "ps") else f"{number}%"


def format_currency(
    value: float,
    currency: str = "USD",
    locale: str | None = "en",
    *,
    decimals: int = 2,
) -> str:
    """Currency amount; symbol prefix for en, suffix for fa/ps.
    Unknown currencies render as their ISO code."""
    base = base_locale(locale)
    code = currency.upper()
    symbol = _CURRENCY_SYMBOLS.get(code, code)
    number = format_number(abs(value), base, decimals=decimals)
    if base in ("fa", "ps"):
        rendered = f"{number} {symbol}"
    elif symbol == code:
        rendered = f"{code} {number}"
    else:
        rendered = f"{symbol}{number}"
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
    # Gregorian month names as used in Dari / Pashto.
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
_WEEKDAYS = {
    "en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
    "fa": ["دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه", "یکشنبه"],
    "ps": ["دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه", "یکشنبه"],
}


def format_date(
    value: date | datetime | str,
    locale: str | None = "en",
    *,
    style: str = "medium",
) -> str:
    """Format a date (Gregorian calendar; no Jalali conversion).

    Styles: ``iso`` (YYYY-MM-DD, ASCII digits), ``short``, ``medium``,
    ``long`` (with weekday). fa/ps use local month names + shaped digits.
    """
    if isinstance(value, str):
        value = date.fromisoformat(value[:10])
    if isinstance(value, datetime):
        value = value.date()
    base = base_locale(locale)
    if style == "iso":
        return value.isoformat()
    months = _MONTHS.get(base, _MONTHS["en"])
    month_name = months[value.month - 1]
    if style == "short":
        rendered = (
            f"{value.month}/{value.day}/{value.year}"
            if base == "en"
            else f"{value.year}/{value.month}/{value.day}"
        )
        return shape_digits(rendered, base)
    if base == "en":
        rendered = f"{month_name} {value.day}, {value.year}"
        if style == "long":
            rendered = f"{_WEEKDAYS['en'][value.weekday()]}, {rendered}"
        return rendered
    rendered = f"{value.day} {month_name} {value.year}"
    if style == "long":
        weekdays = _WEEKDAYS.get(base, _WEEKDAYS["en"])
        rendered = f"{weekdays[value.weekday()]}، {rendered}"
    return shape_digits(rendered, base)


# ---------------------------------------------------------------------------
# Template + validation integration
# ---------------------------------------------------------------------------


def make_translator_filter(translator: Translator, locale: str | None = None) -> Callable[..., str]:
    """Template filter: ``{{ "welcome" | t(name="Ada") }}``.

    Register as e.g. ``Environment(filters={"t": make_translator_filter(tr, "fa")})``.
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
    """Validation message catalog for ``locale`` (en/fa/ps, en fallback).

    Prefers ``spanstack_validation.messages.MESSAGES`` when that package
    is installed so the two never drift; otherwise the bundled mirror.
    """
    base = base_locale(locale)
    catalogs: Mapping[str, Mapping[str, str]] = VALIDATION_MESSAGES
    try:
        from spanstack_validation.messages import MESSAGES

        catalogs = MESSAGES
    except ImportError:
        pass
    return dict(catalogs.get(base) or catalogs["en"])


def validation_message(locale: str | None, key: str, field: str = "", **params: Any) -> str:
    """One formatted validation message, e.g.
    ``validation_message("fa", "required", field="نام")``."""
    template = messages_for(locale).get(key) or messages_for("en").get(key, key)
    return _interpolate(template, {"field": field, **params})
