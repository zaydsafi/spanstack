# Locale defaults for generated frontends / Studio (globalization).
#
# Spanstack is global: the default locale everywhere is English ("en").
# Other locales -- including Pashto ("ps") and Persian/Dari ("fa") -- are
# supported options, never the default.  RTL locales flip ``dir`` to "rtl".
from __future__ import annotations

import html
import re

DEFAULT_LOCALE = "en"
# Sample locales shipped in generated templates; apps may add any BCP-47 tag.
SUPPORTED_LOCALES: tuple[str, ...] = ("en", "es", "ar", "fa", "ps")
LOCALE_LABELS: dict[str, str] = {
    "en": "English",
    "es": "Español",
    "ar": "العربية",
    "fa": "فارسی",
    "ps": "پښتو",
}
RTL_LOCALES: frozenset[str] = frozenset(
    {"ar", "fa", "ps", "ur", "he", "yi", "dv", "ckb", "sd", "ug"}
)
_LOCALE_RE = re.compile(r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*$")

# Sample strings for generated templates (extend per app).
SAMPLE_MESSAGES: dict[str, dict[str, str]] = {
    "en": {"welcome": "Welcome", "language": "Language"},
    "es": {"welcome": "Bienvenido", "language": "Idioma"},
    "ar": {"welcome": "مرحبا", "language": "اللغة"},
    "fa": {"welcome": "خوش آمدید", "language": "زبان"},
    "ps": {"welcome": "ښه راغلاست", "language": "ژبه"},
}


def normalize_locale(locale: str | None, default: str = DEFAULT_LOCALE) -> str:
    """Canonical BCP-47-ish tag (``EN-us`` -> ``en-US``); invalid -> default."""
    candidate = str(locale or "").strip().replace("_", "-")
    if not _LOCALE_RE.match(candidate):
        return default
    parts = candidate.split("-")
    return "-".join([parts[0].lower(), *[p.upper() if len(p) == 2 else p for p in parts[1:]]])


def base_locale(locale: str | None) -> str:
    return normalize_locale(locale).split("-")[0]


def is_rtl(locale: str | None) -> bool:
    return base_locale(locale) in RTL_LOCALES


def direction_for(locale: str | None) -> str:
    """``"rtl"`` for ar/fa/ps/... else ``"ltr"``."""
    return "rtl" if is_rtl(locale) else "ltr"


def resolve_locale(
    requested: str | None,
    supported: tuple[str, ...] | list[str] = SUPPORTED_LOCALES,
    default: str = DEFAULT_LOCALE,
) -> str:
    """Best supported match for ``requested`` (exact, then base), else default."""
    wanted = normalize_locale(requested, default="")
    if not wanted:
        return default
    normalized = [normalize_locale(s) for s in supported]
    if wanted in normalized:
        return wanted
    base = wanted.split("-")[0]
    return base if base in normalized else default


def html_attrs(locale: str | None = DEFAULT_LOCALE) -> str:
    """Attributes for the generated ``<html>`` tag, e.g. ``lang="fa" dir="rtl"``."""
    loc = normalize_locale(locale)
    return f'lang="{html.escape(loc, quote=True)}" dir="{direction_for(loc)}"'


def language_switcher_html(
    current: str = DEFAULT_LOCALE,
    supported: tuple[str, ...] | list[str] = SUPPORTED_LOCALES,
    *,
    element_id: str = "locale-switcher",
) -> str:
    """A ``<select>`` language switcher for generated templates.

    Pair with JS that on change sets ``document.documentElement.lang`` and
    ``document.documentElement.dir`` (see @spanstack/i18n ``applyLocale``).
    """
    cur = resolve_locale(current, supported)
    options = "".join(
        f'<option value="{html.escape(loc, quote=True)}"'
        f"{' selected' if loc == cur else ''}>"
        f"{html.escape(LOCALE_LABELS.get(base_locale(loc), loc))}</option>"
        for loc in (normalize_locale(s) for s in supported)
    )
    label = SAMPLE_MESSAGES.get(base_locale(cur), SAMPLE_MESSAGES["en"])["language"]
    return (
        f"<label>{html.escape(label)} "
        f'<select id="{html.escape(element_id, quote=True)}" '
        f'aria-label="{html.escape(label, quote=True)}">{options}</select></label>'
    )
