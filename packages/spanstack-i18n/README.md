# spanstack-i18n

Internationalization for Spanstack — global-first. Bundled locales:
English (`en`), Spanish (`es`), French (`fr`), German (`de`), Portuguese
(`pt`), Russian (`ru`), Arabic (`ar`), Urdu (`ur`), Hindi (`hi`), Chinese
(`zh`), Japanese (`ja`), Turkish (`tr`), Dari (`fa`) and Pashto (`ps`).
Stdlib-only.

```python
from spanstack_i18n import Translator, fallback_chain, format_number, negotiate

translator = Translator(
    catalogs={
        "en": {
            "welcome": "Welcome, {name}!",
            "items": {"one": "{count} item", "other": "{count} items"},
        },
        "es": {
            "welcome": "Te damos la bienvenida, {name}!",
            "items": {"one": "{count} elemento", "other": "{count} elementos"},
        },
        "ru": {
            "items": {
                "one": "{count} элемент",
                "few": "{count} элемента",
                "many": "{count} элементов",
                "other": "{count} элемента",
            },
        },
    },
    default_locale="es",
    fallback_locale="en",
)
translator.t("welcome", name="Ada")
translator.t("items", locale="ru", count=3)  # plural form per CLDR rules
translator.load_json("fr", "locales/fr.json")  # or Translator.from_directory("locales")
fallback_chain("es-MX")  # ["es-mx", "es", "en"]
locale = negotiate("es-MX,es;q=0.9,en;q=0.5", ["en", "es", "fr"])  # "es"
format_number(1234.5, "de")  # "1.234,50"
format_number(1234567, "hi")  # "12,34,567" (Indian grouping)
format_number(1234.5, "ar")  # "١٬٢٣٤٫٥٠"
```

- `Translator`: dict catalogs (nested dicts flatten to dotted keys), JSON
  files/strings/directories, locale fallback chains (`es-MX` → `es` →
  fallback; `zh-Hant-TW` → `zh-hant` → `zh`), `{name}` interpolation
  (unknown placeholders left as-is), pluralization via
  `{"one": ..., "other": ...}` dicts (plus `zero`/`two`/`few`/`many`
  where the language uses them), `key.one`/`key.other` entries or
  `[one, other]` lists. Missing keys return the key (or `default=`).
- Plural rules (CLDR cardinal): ru `one`/`few`/`many`/`other`, ar all six
  forms (`zero`/`one`/`two`/`few`/`many`/`other`), zh/ja `other`-only,
  fr/pt/hi/fa `one` covers 0, es/fr/pt `many` for exact millions,
  en/de/tr/ur/ps `one` iff count == 1. `plural_category(locale, count)`
  and `plural_categories(locale)` expose the rules.
- Negotiation: `parse_accept_language(header)` (q-values, stable order)
  and `negotiate(header, available, default=...)` (fallback chain per
  preference, then base-language match, then `*`). Aliases: `prs`/`dari`
  → `fa`, `pus` → `ps`, `iw` → `he`.
- Formatting: `format_number` / `format_percent` / `format_currency` /
  `format_date` (iso/short/medium/long) for all 14 locales — CLDR
  separators, digit shaping (ar ٠-٩; ur/fa/ps ۰-۹; hi keeps Latin digits
  with Indian grouping), percent/currency placement, local Gregorian
  month and weekday names. `shape_digits`/`unshape_digits`,
  `is_rtl`/`text_direction` (RTL: ar/ur/fa/ps, plus he detection even
  though no Hebrew catalog is bundled).
- Completeness: `check_catalog_completeness(catalogs, "en")` (or
  `translator.check_completeness()`) reports missing/extra keys, missing
  plural forms and placeholder mismatches per locale. CLI:
  `python -m spanstack_i18n check locales/` (exit 1 if incomplete).
- Templates: `make_translator_filter(translator, locale)` for
  `{{ "welcome" | t(name="Ada") }}` and `make_translator_context(...)`
  providing `t`/`_`, `locale`, `dir` and bound formatters.
- Validation: `messages_for(locale)` returns the validation message
  catalog for any of the 14 locales (prefers `spanstack_validation`'s
  when installed, bundled mirror otherwise);
  `validation_message(locale, key, field=...)` formats one.
- Bundled `SAMPLE_CATALOGS` (small UI string set for all 14 locales) via
  `default_translator()`.

**Starter/draft translations:** the bundled sample catalogs and the
non-English validation messages are starter translations meant to
demonstrate the machinery — review them with a native speaker before
shipping to users (`SAMPLE_CATALOG_NOTE` says the same in code).

Limits: Gregorian dates only (no Jalali/Hijri conversion), no ICU
MessageFormat, plural operands come from a float (compact/exponent forms
are not distinguished), region variants share the base language's
formatting except `es-MX`/`es-419`/`es-US` number separators, currency
symbols cover common codes (others render as the ISO code), and locales
outside the bundled set fall back to English plural/formatting rules
(user catalogs and RTL detection for `he` still work).
