"""Spanstack i18n: translation, locale negotiation and formatting.

Global-first: bundled locales en/es/fr/de/pt/ru/ar/ur/hi/zh/ja/tr/fa/ps.
"""

from spanstack_i18n.catalogs import SAMPLE_CATALOG_NOTE, SAMPLE_CATALOGS, VALIDATION_MESSAGES
from spanstack_i18n.core import (
    RTL_LOCALES,
    SUPPORTED_LOCALES,
    Translator,
    base_locale,
    check_catalog_completeness,
    default_translator,
    fallback_chain,
    format_currency,
    format_date,
    format_number,
    format_percent,
    is_rtl,
    make_translator_context,
    make_translator_filter,
    messages_for,
    negotiate,
    normalize_locale,
    parse_accept_language,
    plural_categories,
    plural_category,
    shape_digits,
    text_direction,
    translator_context,
    unshape_digits,
    validation_message,
)

__version__ = "0.23.0-alpha"

__all__ = [
    "RTL_LOCALES",
    "SAMPLE_CATALOGS",
    "SAMPLE_CATALOG_NOTE",
    "SUPPORTED_LOCALES",
    "VALIDATION_MESSAGES",
    "Translator",
    "__version__",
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
