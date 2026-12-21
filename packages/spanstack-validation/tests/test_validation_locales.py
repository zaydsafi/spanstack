# spanstack-validation globalization: message catalogs for 14 locales,
# region/script fallback chains, placeholder parity with English.
import re

import pytest
from spanstack_validation import SUPPORTED_LOCALES, Schema, String, messages_for, resolve_locale
from spanstack_validation.messages import MESSAGES, fallback_chain, format_message, normalize_locale

ALL_LOCALES = ["en", "es", "fr", "de", "pt", "ru", "ar", "ur", "hi", "zh", "ja", "tr", "fa", "ps"]
PLACEHOLDER_RE = re.compile(r"\{(\w+)\}")


def test_supported_locales():
    assert list(SUPPORTED_LOCALES) == ALL_LOCALES
    assert set(MESSAGES) == set(ALL_LOCALES)


def test_catalogs_complete_with_placeholder_parity():
    english = MESSAGES["en"]
    for locale in ALL_LOCALES:
        catalog = MESSAGES[locale]
        assert set(catalog) == set(english), locale
        for key, template in catalog.items():
            assert template.strip(), (locale, key)
            assert set(PLACEHOLDER_RE.findall(template)) == set(
                PLACEHOLDER_RE.findall(english[key])
            ), (locale, key)
            if locale != "en":
                assert template != english[key], (locale, key)


def test_fallback_chain_and_resolve():
    assert fallback_chain("es-MX") == ["es-mx", "es", "en"]
    assert fallback_chain("zh-Hant-TW") == ["zh-hant-tw", "zh-hant", "zh", "en"]
    assert resolve_locale("es-MX") == "es"
    assert resolve_locale("pt-BR") == "pt"
    assert resolve_locale("zh-Hans-CN") == "zh"
    assert resolve_locale("de-AT") == "de"
    assert resolve_locale("ar-EG") == "ar"
    assert resolve_locale("prs") == "fa"
    assert resolve_locale("pus") == "ps"
    assert resolve_locale("ko-KR") == "en"  # unsupported -> default
    assert resolve_locale(None) == "en"
    assert normalize_locale("es-MX") == "es"
    assert normalize_locale(None) == "en"
    with pytest.raises(ValueError):
        normalize_locale("ko")


def test_messages_for_fallback():
    assert messages_for("es-MX") == MESSAGES["es"]
    assert messages_for("fr-CA") == MESSAGES["fr"]
    assert messages_for("ko") == MESSAGES["en"]
    assert messages_for() == MESSAGES["en"]
    # Returned catalog is a copy.
    messages_for("es")["required"] = "mutated"
    assert MESSAGES["es"]["required"] != "mutated"


def test_format_message_locales():
    assert format_message("es", "required", "Nombre") == "Nombre es obligatorio."
    assert format_message("de", "min_length", "Name", min=3) == (
        "Name muss mindestens 3 Zeichen lang sein."
    )
    assert format_message("ja", "required", "名前") == "名前 は必須です。"
    assert format_message("es-MX", "required", "Nombre") == "Nombre es obligatorio."
    assert format_message("ko", "required", "Name") == "Name is required."
    assert format_message("en", "no_such_key", "Name") == "no_such_key"


def test_schema_errors_in_new_locales():
    fields = {"name": String(min_length=3)}
    expectations = {
        "es": "obligatorio",
        "fr": "requis",
        "de": "erforderlich",
        "pt": "obrigatório",
        "ru": "обязательно",
        "ar": "مطلوب",
        "ur": "ضروری",
        "hi": "आवश्यक",
        "zh": "必填",
        "ja": "必須",
        "tr": "gereklidir",
    }
    for locale, fragment in expectations.items():
        errors = Schema(fields, locale=locale).errors({})
        assert fragment in errors["name"][0], locale
        assert "name" in errors["name"][0], locale
    # Region tags fall back to the base language in schemas too.
    assert "obligatorio" in Schema(fields, locale="es-MX").errors({})["name"][0]
    # Per-call override with placeholder formatting.
    too_short = Schema(fields).errors({"name": "ab"}, locale="fr")
    assert "3" in too_short["name"][0]
