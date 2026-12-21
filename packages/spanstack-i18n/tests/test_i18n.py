# spanstack-i18n: translator, plurals, negotiation, formatting, templates.
import json
from datetime import date

from spanstack_i18n import (
    SAMPLE_CATALOGS,
    Translator,
    default_translator,
    format_currency,
    format_date,
    format_number,
    format_percent,
    is_rtl,
    make_translator_context,
    make_translator_filter,
    messages_for,
    negotiate,
    parse_accept_language,
    plural_category,
    shape_digits,
    text_direction,
    unshape_digits,
    validation_message,
)


def make_translator():
    return Translator(
        catalogs={
            "en": {
                "welcome": "Welcome, {name}!",
                "items": {"one": "{count} item", "other": "{count} items"},
                "only_en": "Only English",
                "nested": {"deep": "Deep {x}"},
            },
            "fa": {
                "welcome": "خوش آمدید، {name}!",
                "items": {"one": "{count} مورد", "other": "{count} موردها"},
            },
            "ps": {
                "welcome": "ښه راغلاست، {name}!",
                "items": {"one": "{count} توکی", "other": "{count} توکي"},
            },
        },
        default_locale="fa",
        fallback_locale="en",
    )


def test_translate_interpolation_and_fallback():
    tr = make_translator()
    assert tr.t("welcome", name="Ada") == "خوش آمدید، Ada!"
    assert tr.t("welcome", locale="ps", name="Ada") == "ښه راغلاست، Ada!"
    assert tr.t("only_en") == "Only English"  # fallback locale
    assert tr.t("missing.key") == "missing.key"
    assert tr.t("missing.key", default="Fallback") == "Fallback"
    assert tr.t("welcome", locale="en") == "Welcome, {name}!"  # placeholder kept
    assert tr.t("nested.deep", locale="en", x=1) == "Deep 1"


def test_region_locale_resolution():
    tr = make_translator()
    assert tr.t("welcome", locale="fa-AF", name="Ada").startswith("خوش")
    assert tr.with_locale("ps").t("welcome", name="Ada").startswith("ښه")


def test_pluralization_rules():
    tr = make_translator()
    assert tr.t("items", locale="en", count=1) == "1 item"
    assert tr.t("items", locale="en", count=2) == "2 items"
    assert tr.t("items", locale="en", count=0) == "0 items"
    assert tr.t("items", locale="fa", count=0) == "0 مورد"  # fa: 0 is "one"
    assert tr.t("items", locale="fa", count=5) == "5 موردها"
    assert tr.t("items", locale="ps", count=1) == "1 توکی"
    assert tr.t("items", locale="ps", count=3) == "3 توکي"
    assert plural_category("fa", 1) == "one"
    assert plural_category("ps", 0) == "other"
    assert tr.ngettext("items", 2, locale="en") == "2 items"


def test_json_catalogs(tmp_path):
    (tmp_path / "en.json").write_text(json.dumps({"hello": "Hello {name}"}), encoding="utf-8")
    (tmp_path / "fa.json").write_text(
        json.dumps({"hello": "سلام {name}"}, ensure_ascii=False), encoding="utf-8"
    )
    tr = Translator.from_directory(tmp_path, default_locale="fa")
    assert tr.t("hello", name="Ada") == "سلام Ada"
    tr.load_json("ps", '{"hello": "سلام {name}"}')
    assert tr.t("hello", locale="ps", name="Ada") == "سلام Ada"
    assert set(tr.available_locales) == {"en", "fa", "ps"}


def test_accept_language_parsing_and_negotiation():
    parsed = parse_accept_language("ps-AF,fa;q=0.8,en;q=0.5,fr;q=0,bad;q=x")
    assert parsed == [("ps-af", 1.0), ("fa", 0.8), ("en", 0.5)]
    assert negotiate("ps-AF,fa;q=0.8", ["en", "fa", "ps"]) == "ps"
    assert negotiate("fr,de;q=0.9", ["en", "fa"], default="en") == "en"
    assert negotiate("*", ["fa", "en"]) == "fa"
    assert negotiate(None, ["en"], default="en") == "en"
    assert negotiate(["prs", "en"], ["en", "fa"]) == "fa"  # Dari alias
    assert negotiate("en-US", ["fa", "en-GB"]) == "en-gb"  # base-language match


def test_number_formatting_and_digits():
    assert format_number(1234.5, "en") == "1,234.50"
    assert format_number(1234, "en") == "1,234"
    assert format_number(1234.5, "fa") == "۱٬۲۳۴٫۵۰"
    assert format_number(1234.5, "ps", decimals=1) == "۱٬۲۳۴٫۵"
    assert format_number(-42, "fa") == "-۴۲"
    assert format_number(1000000, "en", grouping=False) == "1000000"
    assert shape_digits("Room 42", "ps") == "Room ۴۲"
    assert unshape_digits("۴۲") == "42"
    assert format_percent(0.25, "en") == "25%"
    assert format_percent(0.25, "fa") == "۲۵٪"


def test_currency_formatting():
    assert format_currency(1234.5, "USD", "en") == "$1,234.50"
    assert format_currency(250, "AFN", "ps") == "۲۵۰٫۰۰ ؋"
    assert format_currency(10, "XYZ", "en") == "XYZ 10.00"
    assert format_currency(-5, "USD", "en") == "-$5.00"


def test_date_formatting():
    day = date(2026, 12, 21)  # a Monday
    assert format_date(day, "en", style="iso") == "2026-12-21"
    assert format_date(day, "en") == "December 21, 2026"
    assert format_date(day, "en", style="long") == "Monday, December 21, 2026"
    assert format_date(day, "fa") == "۲۱ دسمبر ۲۰۲۶"
    assert format_date("2026-01-05", "ps", style="short") == "۲۰۲۶/۱/۵"
    assert is_rtl("fa") and is_rtl("ps-AF") and not is_rtl("en")
    assert text_direction("ps") == "rtl"
    assert text_direction("en") == "ltr"


def test_template_filter_and_context():
    tr = make_translator()
    t_filter = make_translator_filter(tr, "en")
    assert t_filter("welcome", name="Ada") == "Welcome, Ada!"
    assert t_filter("items", count=2) == "2 items"
    context = make_translator_context(tr, "fa")
    assert context["locale"] == "fa"
    assert context["dir"] == "rtl"
    assert context["t"]("welcome", name="Ada").startswith("خوش")
    assert context["format_number"](42) == "۴۲"
    assert context["_"]("items", count=1) == "1 مورد"


def test_validation_messages():
    assert messages_for("en")["required"] == "{field} is required."
    assert messages_for("fa-AF")["required"] == "{field} الزامی است."
    assert messages_for("xx")["required"] == "{field} is required."  # fallback
    assert validation_message("ps", "required", field="نوم") == "نوم اړین دی."
    assert validation_message("en", "min_length", field="Name", min=3) == (
        "Name must be at least 3 characters long."
    )


def test_sample_catalogs():
    tr = default_translator("ps")
    assert set(SAMPLE_CATALOGS) == {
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
    }
    assert tr.t("welcome", name="Ada") == "ښه راغلاست، Ada!"
    assert tr.t("items", locale="en", count=2) == "2 items"
    assert tr.t("search", locale="fa") == "جستجو"
