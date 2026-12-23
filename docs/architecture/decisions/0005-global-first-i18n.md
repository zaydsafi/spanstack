# ADR 0005: Global-first i18n, money, timezones, and RTL

- Status: Accepted (implemented 0.19 "Global"; i18n foundations 0.15)
- Related: [../../global.md](../../global.md),
  [../../known-limitations.md](../../known-limitations.md)

## Context

Spanstack is built for developers everywhere. Retrofitting
internationalisation after APIs settle is painful: validation
messages, plural rules, currency formatting, timezones, and
right-to-left layout all leak into public surface area.

## Decision

Treat global support as a **core design constraint**, not a plugin:
14 locales (`en es fr de pt ru ar ur hi zh ja tr fa ps`) for i18n
catalogs, validation messages, CLDR plural rules, and
number/percent/currency/date formatting; locale negotiation with
fallback (`es-MX → es → en`); RTL detection and `lang`/`dir`
handling in templates/Studio/generated apps; 67 ISO 4217 currencies
in `spanstack-money` with locale formatting; worldwide IANA
timezone reference data in `spanstack-geo`. English is the default
locale; every other locale is a first-class option.

## Consequences

- New user-facing strings need catalog keys and plural forms;
  completeness is machine-checked.
- Honest limits are documented, not hidden: bundled translations
  are starter/draft quality (not native-speaker reviewed), dates
  are Gregorian only (no Jalali/Hijri, no ICU MessageFormat),
  formatting tables are curated (not full CLDR), and
  timezone-by-coordinates is a coarse subset.
- Not claimed: translation quality, legal/compliance localisation,
  or full CLDR/ICU parity. Native-speaker review is roadmap work.

## Alternatives considered

- English-only core with i18n as an add-on package: rejected —
  validation/templates/money APIs would bake in English assumptions.
- Depend on a full ICU/CLDR stack: rejected for now — zero-runtime-
  dependency goal; curated tables with honest limits fit alpha.
