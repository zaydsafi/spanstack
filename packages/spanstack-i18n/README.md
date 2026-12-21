# spanstack-i18n

Internationalization for Spanstack — English, Dari (`fa`) and Pashto (`ps`)
first-class. Stdlib-only.

```python
from spanstack_i18n import Translator, format_currency, format_number, negotiate

translator = Translator(
    catalogs={
        "en": {
            "welcome": "Welcome, {name}!",
            "items": {"one": "{count} item", "other": "{count} items"},
        },
        "fa": {
            "welcome": "خوش آمدید، {name}!",
            "items": {"one": "{count} مورد", "other": "{count} مورد"},
        },
    },
    default_locale="fa",
    fallback_locale="en",
)
translator.t("welcome", name="Ada")
translator.t("items", count=3)  # plural form per locale rules
translator.load_json("ps", "locales/ps.json")  # or Translator.from_directory("locales")
locale = negotiate("ps-AF,fa;q=0.8,en;q=0.5", ["en", "fa", "ps"])  # "ps"
format_number(1234.5, "fa")  # "۱٬۲۳۴٫۵"
format_currency(250, "AFN", "ps")  # "۲۵۰٫۰۰ ؋"
```

- `Translator`: dict catalogs (nested dicts flatten to dotted keys), JSON
  files/strings/directories, fallback locale chain (`fa-AF` → `fa` → fallback),
  `{name}` interpolation (unknown placeholders left as-is), pluralization
  via `{"one": ..., "other": ...}` values, `key.one`/`key.other` entries or
  `[one, other]` lists. Missing keys return the key (or `default=`).
  Plural rules (CLDR): en/ps `one` iff count == 1; fa `one` iff count ∈ {0, 1}.
- Negotiation: `parse_accept_language(header)` (q-values, stable order) and
  `negotiate(header, available, default=...)` (exact → base language → `*`).
  Aliases: `prs`/`dari` → `fa`, `pus` → `ps`.
- Formatting: `format_number` / `format_percent` / `format_currency` /
  `format_date` (iso/short/medium/long) for en/fa/ps, with fa/ps digit
  shaping (۰-۹), Arabic thousands/decimal separators, local Gregorian month
  and weekday names. `shape_digits`/`unshape_digits`, `is_rtl`/`text_direction`.
- Templates: `make_translator_filter(translator, locale)` for
  `{{ "welcome" | t(name="Ada") }}` and `make_translator_context(...)`
  providing `t`/`_`, `locale`, `dir` and bound formatters.
- Validation: `messages_for(locale)` returns the en/fa/ps validation message
  catalog (prefers `spanstack_validation`'s when installed, bundled mirror
  otherwise); `validation_message(locale, key, field=...)` formats one.
- Bundled `SAMPLE_CATALOGS` (en/fa/ps UI strings) via `default_translator()`.

Limits: Gregorian dates only (no Jalali/Hijri conversion), plural categories
are `one`/`other` only, no ICU MessageFormat, currency symbols cover
USD/EUR/GBP/AFN (others render as ISO code).
