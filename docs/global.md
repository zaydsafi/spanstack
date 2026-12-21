# Spanstack is global

Spanstack is built for developers everywhere — worldwide languages,
currencies, timezones, and both left-to-right and right-to-left
interfaces. English is the default locale; every other supported
locale is a first-class option you switch to, never a default you
have to switch away from. Pashto (`ps`) and Dari/Persian (`fa`)
support is one part of that broad coverage, alongside Arabic, Urdu,
Spanish, French, German, Portuguese, Russian, Hindi, Chinese,
Japanese, and Turkish.

## Supported locales (0.19.0-alpha)

Sample i18n catalogs, validation messages, plural rules, and
number/percent/currency/date formatting ship for 14 locales:

`en es fr de pt ru ar ur hi zh ja tr fa ps`

- **Negotiation/fallback:** `es-MX → es → en`,
  `zh-Hant-TW → zh-hant → zh → en` (Accept-Language aware).
- **Plurals:** CLDR cardinal rules per family — Russian
  one/few/many/other, Arabic all six forms, Chinese/Japanese
  other-only, Romance "many" for exact millions, and more.
- **RTL:** `ar`, `ur`, `fa`, `ps`, and `he` (detection) are
  right-to-left; templates and Studio set `lang`/`dir` when the
  locale changes. Generated apps default to
  `<html lang="en" dir="ltr">` with a language switcher sample
  (en/es/ar/fa in the vanilla template; `@spanstack/i18n` SDK and
  Nuxt plugin for the rest).
- **Honest quality note:** bundled catalogs and validation messages
  are starter/draft translations, not native-speaker reviewed.
  Chinese is Simplified. Dates are Gregorian only (no Jalali/Hijri);
  no ICU MessageFormat. Check your catalogs with
  `python -m spanstack_i18n check <dir>`.

## Currencies and money

`spanstack-money` registers 67 major world currencies (ISO 4217
minor units, including 0-decimal JPY/KRW and 3-decimal KWD/BHD)
and formats amounts for the same 14 locales — grouping/decimal
separators, symbol placement, digit shaping (Arabic-Indic and
Eastern Arabic digits), and Indian lakh grouping for `hi`/`ur`.
It is a curated table, not full CLDR; region variants share base
formatting. FX rates are bring-your-own.

## Timezones and countries

`spanstack-geo` maps coordinates to IANA timezones with 141 coarse
boxes / 140 zone names across the Americas, Europe, Africa, Asia,
and Oceania (SUBSET: rectangles misassign near borders, oceans
return `None` rather than guessing). A country reference helper
covers 70 countries with ISO alpha-2/alpha-3 codes, capital,
currency, main languages, and calling code.

## Sentiment lexicons

`spanstack-ml` sentiment starter lexicons cover
`en es fr de ar fa ps` — small hand-written drafts (a few dozen
words each), not reviewed corpora.

## Adding a language

1. Copy a sample catalog from `spanstack-i18n`, translate the keys,
   and register it with the translator; plural forms follow the
   locale's CLDR categories (`plural_categories(locale)`).
2. Add validation messages mirroring
   `spanstack_validation.messages` keys.
3. Run the completeness checker; missing keys/forms and placeholder
   mismatches are reported before they reach users.
4. For RTL languages, confirm `is_rtl(locale)` and let templates
   set `dir="rtl"`.
