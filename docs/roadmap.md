# Roadmap Beyond 0.24.0-alpha

All 12 brief milestones are implemented at alpha quality, plus
optional ready-made templates (0.20, docs/templates.md) and
advanced batches 1-6 (0.15-0.24, docs/advanced.md) and MVC
architecture (0.22-0.23, docs/mvc.md). Everything
below is PLANNED — none of it exists yet.

## Before any public launch (gates)

1. Trademark/domain/namespace/social/GitHub-org clearance (§0.8).
2. Push to GitHub; prove CI on Linux/macOS/Windows, Python 3.11–3.13.
3. Security audit by a third party; replace unaudited crypto paths.
4. Decide license (MIT is a placeholder) and governance.

## 1.0 hardening candidates

- Live verification: PostgreSQL/MySQL, AI providers with real keys,
  OIDC/SAML against real IdPs, Redis queue/cache, LDAP, passkey
  attestation trust (x5c/MDS), live Stripe/SMS/push providers.
- Desktop Studio build (Tauri) on macOS/Windows/Linux + signing.
- npm-build React/Next/Vue/Nuxt templates; compile visual codegen.
- Production ASGI server integration + load testing vs peers
  (honest benchmark methodology, no fastest claims).
- Hosted package registry + marketplace with public-key signing,
  plugin sandboxing, abuse/moderation process.
- Language: IR/optimization, native/WASM backends, user generics.
- Database visual manager, gRPC; GraphQL subscriptions/interfaces, i18n Jalali/ICU; analytics/experiments persistence, Sentry-server parity, backup AEAD + remote storage, geo boundary dataset, full RRULE.
- LTS policy, deprecation cycle enforcement, upgrade automation.

Versioning follows semver; alpha releases may break APIs. See
[compatibility.md](compatibility.md) and
[release-checklist.md](release-checklist.md).
