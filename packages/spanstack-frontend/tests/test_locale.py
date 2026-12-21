# Globalization: English is the default locale everywhere in generated
# frontends; es/ar/fa/ps are supported options, ar/fa/ps flip dir=rtl.
from spanstack_frontend import (
    DEFAULT_LOCALE,
    SUPPORTED_LOCALES,
    FrontendConfig,
    direction_for,
    html_attrs,
    is_rtl,
    language_switcher_html,
    load_frontend_config,
    normalize_locale,
    resolve_locale,
    write_frontend_config,
)


def test_default_locale_is_english():
    assert DEFAULT_LOCALE == "en"
    assert SUPPORTED_LOCALES[0] == "en"
    assert {"es", "ar", "fa", "ps"} <= set(SUPPORTED_LOCALES)
    assert FrontendConfig().locale == "en"
    assert FrontendConfig().locales == SUPPORTED_LOCALES


def test_normalize_and_resolve_fall_back_to_english():
    assert normalize_locale("EN-us") == "en-US"
    assert normalize_locale("fa_AF") == "fa-AF"
    assert normalize_locale(None) == "en"
    assert normalize_locale("not a locale!") == "en"
    assert resolve_locale("es-MX") == "es"
    assert resolve_locale("fa") == "fa"
    assert resolve_locale("xx") == "en"
    assert resolve_locale(None) == "en"


def test_rtl_direction_and_html_attrs():
    for loc in ("ar", "fa", "ps", "fa-AF", "ar-EG"):
        assert is_rtl(loc) and direction_for(loc) == "rtl"
    for loc in ("en", "es", None):
        assert not is_rtl(loc) and direction_for(loc) == "ltr"
    assert html_attrs() == 'lang="en" dir="ltr"'
    assert html_attrs("fa") == 'lang="fa" dir="rtl"'


def test_language_switcher_defaults_to_english():
    html = language_switcher_html()
    assert 'id="locale-switcher"' in html
    assert '<option value="en" selected>English</option>' in html
    for loc in ("es", "ar", "fa", "ps"):
        assert f'value="{loc}"' in html
    assert '<option value="fa" selected>' in language_switcher_html("fa")


def test_frontend_config_locale_roundtrip(tmp_path):
    write_frontend_config(tmp_path, FrontendConfig(framework="react"))
    text = (tmp_path / "spanstack.toml").read_text()
    assert 'locale = "en"' in text
    loaded = load_frontend_config(tmp_path)
    assert loaded.locale == "en" and "fa" in loaded.locales
    write_frontend_config(tmp_path, FrontendConfig(locale="fa", locales=("en", "fa")))
    loaded = load_frontend_config(tmp_path)
    assert loaded.locale == "fa" and loaded.locales == ("en", "fa")
