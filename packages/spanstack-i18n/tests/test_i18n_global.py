# spanstack-i18n globalization: 14 locales, CLDR plurals, fallback chains,
# RTL detection, formatting samples, catalog completeness.
import json
from datetime import date

import pytest
from spanstack_i18n import (
    SAMPLE_CATALOG_NOTE,
    SAMPLE_CATALOGS,
    SUPPORTED_LOCALES,
    VALIDATION_MESSAGES,
    Translator,
    check_catalog_completeness,
    default_translator,
    fallback_chain,
    format_currency,
    format_date,
    format_number,
    format_percent,
    is_rtl,
    messages_for,
    negotiate,
    plural_categories,
    plural_category,
    shape_digits,
    text_direction,
    unshape_digits,
    validation_message,
)
from spanstack_i18n.__main__ import main as cli_main

ALL_LOCALES = ["en", "es", "fr", "de", "pt", "ru", "ar", "ur", "hi", "zh", "ja", "tr", "fa", "ps"]


def test_supported_locales_global_first():
    assert list(SUPPORTED_LOCALES) == ALL_LOCALES
    assert set(SAMPLE_CATALOGS) == set(ALL_LOCALES)
    assert set(VALIDATION_MESSAGES) == set(ALL_LOCALES)
    assert "draft" in SAMPLE_CATALOG_NOTE.lower()


def test_fallback_chains():
    assert fallback_chain("es-MX") == ["es-mx", "es", "en"]
    assert fallback_chain("pt-BR") == ["pt-br", "pt", "en"]
    assert fallback_chain("zh-Hant-TW") == ["zh-hant-tw", "zh-hant", "zh", "en"]
    assert fallback_chain("fa-AF") == ["fa-af", "fa", "en"]
    assert fallback_chain("en") == ["en"]
    assert fallback_chain("es-MX", default=None) == ["es-mx", "es"]
    assert fallback_chain("prs") == ["fa", "en"]  # alias resolved
    assert fallback_chain(None) == ["en"]


def test_negotiation_fallback_chains():
    available = ["en", "es", "fr", "de", "pt", "zh"]
    assert negotiate("es-MX,fr;q=0.8", available) == "es"
    assert negotiate("pt-BR", available) == "pt"
    assert negotiate("zh-Hant-TW,zh;q=0.9", available) == "zh"
    assert negotiate("de-AT", available) == "de"
    # Script-specific catalog wins over the base language.
    assert negotiate("zh-Hant-TW", ["en", "zh", "zh-hant"]) == "zh-hant"
    # Base preference matches a regional variant in available.
    assert negotiate("es", ["en", "es-mx"]) == "es-mx"
    # Quality order still respected across the chain.
    assert negotiate("fr;q=0.9,es-MX;q=1.0", available) == "es"
    assert negotiate("ko,ja;q=0.5", available, default="en") == "en"


def test_translator_locale_fallback_chain():
    tr = Translator(
        catalogs={"en": {"hi": "Hello"}, "es": {"hi": "Hola"}, "zh": {"hi": "你好"}},
        default_locale="en",
        fallback_locale="en",
    )
    assert tr.t("hi", locale="es-MX") == "Hola"
    assert tr.t("hi", locale="zh-Hans-CN") == "你好"
    assert tr.t("hi", locale="ko-KR") == "Hello"  # unsupported -> fallback locale


def test_plural_rules_per_language_family():
    # Slavic (ru): one/few/many/other.
    assert [plural_category("ru", c) for c in (1, 21, 101)] == ["one"] * 3
    assert [plural_category("ru", c) for c in (2, 3, 4, 22)] == ["few"] * 4
    assert [plural_category("ru", c) for c in (0, 5, 11, 12, 25, 111)] == ["many"] * 6
    assert plural_category("ru", 1.5) == "other"
    # Arabic: all six forms.
    assert plural_category("ar", 0) == "zero"
    assert plural_category("ar", 1) == "one"
    assert plural_category("ar", 2) == "two"
    assert [plural_category("ar", c) for c in (3, 10, 103)] == ["few"] * 3
    assert [plural_category("ar", c) for c in (11, 99, 111)] == ["many"] * 3
    assert [plural_category("ar", c) for c in (100, 102, 1.5)] == ["other"] * 3
    # No-plural languages.
    for locale in ("zh", "ja"):
        assert plural_categories(locale) == ("other",)
        assert [plural_category(locale, c) for c in (0, 1, 2, 100)] == ["other"] * 4
    # one covers 0 in fr/pt/hi/fa; exact millions are "many" in es/fr/pt.
    for locale in ("fr", "pt", "hi", "fa"):
        assert plural_category(locale, 0) == "one"
        assert plural_category(locale, 1) == "one"
        assert plural_category(locale, 2) == "other"
    for locale in ("es", "fr", "pt"):
        assert plural_category(locale, 1_000_000) == "many"
        assert plural_categories(locale) == ("one", "many", "other")
    # one iff count == 1 elsewhere.
    for locale in ("en", "de", "tr", "ur", "ps"):
        assert plural_category(locale, 1) == "one"
        assert plural_category(locale, 0) == "other"
        assert plural_category(locale, 2) == "other"
    assert plural_categories("ru") == ("one", "few", "many", "other")
    assert plural_categories("ar") == ("zero", "one", "two", "few", "many", "other")


def test_plural_translation_ru_and_ar():
    tr = default_translator()
    assert tr.t("items", locale="ru", count=1) == "1 элемент"
    assert tr.t("items", locale="ru", count=3) == "3 элемента"
    assert tr.t("items", locale="ru", count=11) == "11 элементов"
    assert tr.t("items", locale="ar", count=0) == "لا عناصر"
    assert tr.t("items", locale="ar", count=2) == "عنصران"
    assert tr.t("items", locale="ar", count=5) == "5 عناصر"
    assert tr.t("items", locale="ja", count=1) == "1 件"
    assert tr.t("items", locale="zh", count=2) == "2 个项目"
    # Missing category falls back to "other".
    sparse = Translator(catalogs={"ru": {"x": {"other": "{count} шт."}}}, default_locale="ru")
    assert sparse.t("x", count=3) == "3 шт."


def test_rtl_detection():
    for locale in ("ar", "ar-EG", "ur", "ur-PK", "fa", "fa-AF", "ps", "he", "he-IL", "iw"):
        assert is_rtl(locale), locale
        assert text_direction(locale) == "rtl"
    for locale in ("en", "es", "fr", "de", "pt", "ru", "hi", "zh", "ja", "tr"):
        assert not is_rtl(locale), locale
        assert text_direction(locale) == "ltr"


def test_number_formatting_samples():
    assert format_number(1234.5, "en") == "1,234.50"
    assert format_number(1234.5, "es") == "1.234,50"
    assert format_number(1234.5, "es-MX") == "1,234.50"  # region override
    assert format_number(1234.5, "fr") == "1\u202f234,50"
    assert format_number(1234.5, "de") == "1.234,50"
    assert format_number(1234.5, "pt") == "1.234,50"
    assert format_number(1234.5, "ru") == "1\u00a0234,50"
    assert format_number(1234.5, "ar") == "١٬٢٣٤٫٥٠"
    assert format_number(1234.5, "ur") == "۱٬۲۳۴٫۵۰"
    assert format_number(1234567.89, "hi") == "12,34,567.89"  # Indian grouping
    assert format_number(1234.5, "zh") == "1,234.50"
    assert format_number(1234.5, "ja") == "1,234.50"
    assert format_number(1234.5, "tr") == "1.234,50"
    assert format_number(1234.5, "fa") == "۱٬۲۳۴٫۵۰"
    assert format_number(-1234.5, "de") == "-1.234,50"
    assert shape_digits("Room 42", "ar") == "Room ٤٢"
    assert shape_digits("Room 42", "hi") == "Room 42"  # CLDR Latin default
    assert unshape_digits("٤٢") == "42"
    assert unshape_digits("۴۲") == "42"


def test_percent_and_currency_samples():
    assert format_percent(0.25, "en") == "25%"
    assert format_percent(0.25, "tr") == "%25"
    assert format_percent(0.25, "ar") == "٢٥٪"
    assert format_percent(0.25, "ur") == "۲۵٪"
    assert format_percent(0.25, "fr") == "25\u202f%"
    assert format_percent(0.25, "de") == "25\u00a0%"
    assert format_currency(1234.5, "USD", "en") == "$1,234.50"
    assert format_currency(1234.5, "EUR", "de") == "1.234,50 €"
    assert format_currency(1234.5, "EUR", "fr") == "1\u202f234,50 €"
    assert format_currency(1234.5, "JPY", "ja") == "¥1,234.50"
    assert format_currency(1234.5, "INR", "hi") == "₹1,234.50"
    assert format_currency(1234.5, "RUB", "ru") == "1\u00a0234,50 ₽"
    assert format_currency(250, "AFN", "ps") == "۲۵۰٫۰۰ ؋"
    assert format_currency(10, "XYZ", "de") == "10,00 XYZ"
    assert format_currency(10, "XYZ", "en") == "XYZ 10.00"


def test_date_formatting_samples():
    day = date(2026, 12, 21)  # a Monday
    assert format_date(day, "es") == "21 de diciembre de 2026"
    assert format_date(day, "fr") == "21 décembre 2026"
    assert format_date(day, "fr", style="long") == "lundi 21 décembre 2026"
    assert format_date(day, "de") == "21. Dezember 2026"
    assert format_date(day, "de", style="long") == "Montag, 21. Dezember 2026"
    assert format_date(day, "pt") == "21 de dezembro de 2026"
    assert format_date(day, "ru") == "21 декабря 2026"
    assert format_date(day, "ar") == "٢١ ديسمبر ٢٠٢٦"
    assert format_date(day, "ur") == "۲۱ دسمبر ۲۰۲۶"
    assert format_date(day, "hi") == "21 दिसंबर 2026"
    assert format_date(day, "zh") == "2026年12月21日"
    assert format_date(day, "ja", style="long") == "2026年12月21日（月曜日）"
    assert format_date(day, "tr") == "21 Aralık 2026"
    assert format_date(day, "tr", style="long") == "21 Aralık 2026 Pazartesi"
    early = date(2026, 1, 5)
    assert format_date(early, "de", style="short") == "05.01.2026"
    assert format_date(early, "ja", style="short") == "2026/1/5"
    assert format_date(early, "es", style="short") == "5/1/2026"
    assert format_date(early, "ar", style="short") == "٥/١/٢٠٢٦"
    # Every bundled locale formats all styles without falling back to English.
    for locale in ALL_LOCALES:
        for style in ("short", "medium", "long"):
            assert format_date(day, locale, style=style)


def test_sample_catalogs_complete_and_usable():
    report = check_catalog_completeness(SAMPLE_CATALOGS)
    assert set(report) == set(ALL_LOCALES)
    for locale, entry in report.items():
        assert entry["complete"], (locale, entry)
        assert entry["coverage"] == 1.0
    tr = default_translator()
    assert tr.t("welcome", locale="es-MX", name="Ada").startswith("Te damos")
    assert tr.t("search", locale="ja") == "検索"
    assert tr.t("search", locale="ar") == "بحث"
    assert tr.check_completeness()["ru"]["complete"]


def test_completeness_checker_reports_gaps():
    catalogs = {
        "en": {
            "welcome": "Welcome, {name}!",
            "items": {"one": "{count} item", "other": "{count} items"},
            "bye": "Goodbye",
        },
        "ru": {
            "welcome": "Добро пожаловать!",  # placeholder dropped
            "items": {"one": "{count} элемент", "other": "{count} элемента"},
            "extra": "лишнее",
            # "bye" missing; few/many plural forms missing
        },
    }
    report = check_catalog_completeness(catalogs)
    assert report["en"]["complete"]
    ru = report["ru"]
    assert not ru["complete"]
    assert ru["missing"] == ["bye"]
    assert ru["extra"] == ["extra"]
    assert ru["missing_plural_forms"] == {"items": ["few", "many"]}
    assert ru["placeholder_mismatches"]["welcome"] == {"expected": ["name"], "actual": []}
    assert ru["coverage"] == pytest.approx(2 / 3)
    with pytest.raises(ValueError):
        check_catalog_completeness(catalogs, "fr")


def test_completeness_cli(tmp_path, capsys):
    (tmp_path / "en.json").write_text(json.dumps({"welcome": "Welcome, {name}!"}), encoding="utf-8")
    (tmp_path / "es.json").write_text(
        json.dumps({"welcome": "Te damos la bienvenida, {name}!"}, ensure_ascii=False),
        encoding="utf-8",
    )
    assert cli_main(["check", str(tmp_path)]) == 0
    (tmp_path / "es.json").write_text(json.dumps({}), encoding="utf-8")
    assert cli_main(["check", str(tmp_path)]) == 1
    assert "missing: welcome" in capsys.readouterr().out
    assert cli_main(["check", str(tmp_path), "--reference", "fr"]) == 2


def test_validation_messages_all_locales():
    for locale in ALL_LOCALES:
        catalog = messages_for(locale)
        assert set(catalog) == set(VALIDATION_MESSAGES["en"]), locale
    assert messages_for("es-MX")["required"] == "{field} es obligatorio."
    assert messages_for("pt-BR")["required"] == "{field} é obrigatório."
    assert messages_for("zh-Hant-TW")["required"] == "{field} 为必填项。"
    assert messages_for("ko")["required"] == "{field} is required."  # fallback
    assert validation_message("de", "required", field="Name") == "Name ist erforderlich."
    assert validation_message("ar", "min_length", field="الاسم", min=3).startswith("يجب")


def test_validation_mirror_matches_validation_package():
    validation_messages = pytest.importorskip("spanstack_validation.messages")
    assert VALIDATION_MESSAGES == validation_messages.MESSAGES
