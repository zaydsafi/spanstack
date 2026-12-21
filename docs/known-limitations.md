# Known Limitations (consolidated, 0.24.0-alpha)

Spanstack is **0.24.0-alpha** (82 Python packages). Nothing here is production-ready, published,
or legally cleared. Per-milestone detail: [feature-status.md](feature-status.md).

## Launch gates (must clear before any public release)

- Trademark attorney search still required; Spanstack was
  availability-checked on PyPI/npm/GitHub/.dev/.io 2026-12-21, which is
  not clearance. Names not yet secured/registered.
- CI is green on the private GitHub repo (Python + Rust + Frontend, 2026-12-21).
  A Frontend workflow (react/vue/next/nuxt template builds + JS SDK
  tests) was added 2026-12-21 and passes locally and in CI on all five legs (Frontend run #1 green 2026-12-21); visual-codegen npm builds and
  live-DB tests are still not in CI.
- MIT license is a placeholder choice.
- No hosted registry/marketplace, docs site, or deployment exists.

## Verified vs not

- SQLite fully live-tested; PostgreSQL live-tested 2026-12-21
  (16.2, local socket; TCP/password/SSL unverified); MySQL dialect
  SQL-tested only, **not live-verified**. Mongo/Redis/etc: PLANNED.
- AI provider adapters (11) are TESTED-MOCK with recorded-shape
  contract tests, **live-not-verified** (no keys); local provider is
  deterministic offline, not a real model.
- React/Next/Vue/Nuxt templates npm-installed/typechecked/built/
  smoke-served 2026-12-21 (current majors; Frontend CI green 2026-12-21 (run 50798652370, all 5 legs)). Visual codegen
  for React/Next/Vue/Nuxt/Angular/Svelte compile+typecheck-verified;
  generated-app browser runtime unverified.
- Studio frontend tsc+vite build verified 2026-12-21; Tauri desktop
  binary still DESKTOP-BUILD-NOT-VERIFIED (no WebKitGTK/icons here).
  Studio web UI not exercised in a real browser (API + node tests).
- OIDC TESTED-MOCK; SAML is a SUBSET; LDAP PLANNED. Passkeys/WebAuthn
  is a SUBSET (none + packed self-attestation only; pure-Python P-256
  is not constant-time).
  Field encryption is unaudited ChaCha20+HMAC, not AES/Fernet.
- XLSX/ODS/PDF are documented SUBSETS, not Excel-complete.
- Deployment templates (Docker/k8s/Helm/Terraform/platform/CI) are
  STRUCTURAL; docker build NOT-RUN (no Docker in build environment);
  nothing applied to a real cluster/cloud.
- Benchmarks: one shared-CPU machine, one run; Django/FastAPI
  comparison NOT RUN; several native utilities are slower than
  fallbacks (see `benchmarks/RESULTS.md`).
- Registry signing is HMAC shared-secret, not public-key; plugins run
  in-process — permissions are a contract, **not a sandbox**.
- In-memory stores in several places (rate limits, sessions, SCIM,
  admin records, agent memory); analytics is in-memory, no out-of-core.
- Language: gradual typing only; no native/WASM/JIT backend, user
  generics, unions, or operator overloading (PLANNED).
- Dev server is stdlib-based (GIL-bound); production needs a real
  ASGI server, which is not bundled/verified here.

- Advanced batch (0.15): OAuth2/mail/S3/Pillow are TESTED-MOCK (no live
  provider/SMTP/bucket); OAuth id_token unverified; GraphQL has no
  subscriptions/interfaces/unions/SDL; search is term-AND/prefix only;
  i18n Gregorian-only; image is a documented SUBSET; idempotency store
  process-local by default.

## Path to 1.0

See [release-checklist.md](release-checklist.md) and [roadmap.md](roadmap.md).

## Batch 2 limits (0.16.0-alpha)

- Realtime broker is single-process in-memory (no Redis/cross-process
  fan-out, no replay); SSE receive-only.
- Notifications SMS/push are mocks until a provider sender is supplied.
- Payments/Stripe TESTED-MOCK only — no live charges; webhook/event
  stores in-memory by default.
- QR encoder only (no decode), byte mode, versions 1-10.
- Money FX rates are bring-your-own; 14-locale formatting is a
  curated table, not full CLDR.
- PWA push has no RFC 8291 payload encryption or HTTP delivery.
- UI kit has no hydration; native HTML + small tabs script.

## Batch 3 limits (0.17.0-alpha)

- Analytics aggregation is in-memory over queried events; no bot
  filtering/geo/streaming. Experiments tracking is in-memory; no
  sequential-testing correction.
- Error tracking: Sentry envelope ingest is a SUBSET (event items
  only); single-process stores; breadcrumbs/scope tracker-global.
- Backup encryption is a documented stdlib construction (scrypt +
  HMAC-CTR + encrypt-then-MAC), unaudited, not a standardized AEAD;
  manifest stays plaintext; no incremental/remote backups.
- Chunked uploads: per-manager lock only; expiry reaped on access.
- Geo: spherical earth (~0.5% vs geodesic); timezone lookup is a
  coarse rectangle dataset, wrong near borders, None outside coverage.
- Calendar RRULE is a subset (no BYSETPOS/BYWEEKNO/BYMONTH/WKST);
  weeks start Monday.
- SEO audit does not fetch/parse HTML; sitemap 50MB limit unenforced.
- Forms: no client-side conditional toggling; wizard state must stay
  server-side. Admin: no built-in auth (permission callback required
  for safety); list operations run in Python over repository records.

## Batch 4 limits (0.18.0-alpha)

- Commerce/booking/social/chat are single-process in-memory domain
  cores: host app owns persistence, auth, payments (commerce computes
  totals, never charges), notifications delivery, and abuse controls.
  Commerce: one coupon, single flat tax rate, cancel does not restock.
  Booking: same-day windows only, late fee computed not charged.
- LMS/helpdesk SQLite stores are whole-state snapshots, not per-row
  queries. LMS short-answer grading is exact-after-normalization;
  certificate verification is store lookup, not offline signature.
  Helpdesk SLA is wall-clock (no business hours/pause), breach
  detection pull-based.
- Social feed scans all posts per call; chat search is substring scan;
  no attachments/threads/E2E/offline delivery.
- Revisions store whole-record snapshots (no deltas), linear history.
  ETL: no parallelism/scheduling; exactly-once only via SQLite
  rollback; quarantined rows below a watermark are not revisited.
- ML-lite is classical ML only: dense matrices, O(n) kNN, sentiment
  lexicons are a few dozen words per language (en/es/fr/de/ar/fa/ps,
  starter drafts).
- Spans formatter is token-based, not an AST pretty-printer; linter
  unused-checks are name-based. The lexer's `//` ambiguity can break
  parsing of some doc comments (see docs/spans-tools.md).

## Global release limits (0.19.0-alpha)

- Bundled i18n catalogs, validation messages, and sentiment
  lexicons are starter/draft translations, not native-speaker
  reviewed. Gregorian dates only; no ICU MessageFormat.
- Timezone-by-coordinates is a coarse rectangle SUBSET (141 boxes);
  borders misassign, oceans return None. Country data is a
  70-country subset with main languages only.
- Studio/template translation covers shell/sample strings, not
  whole UIs.

## Ready-made template limits (0.20.0-alpha)

- Templates are optional starters, still alpha: single-process dev
  server, SQLite JSON document store for template records, in-app
  notifications only (no email/SMS), starter translations.
- SaaS billing is mock checkout (FakeGateway) — never charges.
- Bootstrap: first profile in a fresh install gets the
  admin/owner/agent/instructor role; seeded demo accounts are for
  local demo only, never production.
- Vendored framework in generated apps is a snapshot from generation
  time; regenerate to refresh. No uploads/media, no live payments.

## Advanced batch 5 limits (0.21.0-alpha)

- CRM/forum/wiki/surveys/kanban/reviews/media/rules/webhooks/privacy
  are single-process in-memory domain cores; the host owns
  persistence, auth/identity, and delivery. IDs are process-local
  sequences a persisting host must map/replace.
- CRM totals never convert currencies; lead scoring is explainable
  rules, not ML. Forum/wiki search is a scan (wiki markdown is a
  subset by design). Anonymous surveys cannot prevent repeats;
  token mode proves token possession only.
- Reviews `verified_purchase` is caller-asserted; auto-flag is
  literal word/link matching. Media variant plans are metadata —
  no image decoding/resizing; alt-text checks are heuristics.
- Rules actions are trusted host callables (only conditions are
  data); untrusted regexes carry ReDoS risk. Webhook transport is
  injected (TESTED-MOCK, deterministic backoff, plain-memory
  secrets; signing is not encryption — use HTTPS).
- Privacy consent cookie is unsigned (server record is the source
  of truth); export/deletion run trusted registered providers/
  erasers whose real effect cannot be verified; no legal advice
  or compliance claim for any regime.

## MVC limits (0.23.0-alpha)

- `.spans` views are server-rendered; no client hydration/component
  framework. `{!! !!}` raw output is the author's responsibility.
- View expressions cannot call methods; only registered helpers
  (url/route/asset/csrf/old/method_field) are callable.
- String model rules cover common cases; richer validation needs
  `spanstack_validation` fields/schemas.
- Enterprise admin keeps inline HTML (zero-dependency package);
  Studio/frontend/visual/report pages keep their own extensions —
  see the audit in feature-status.md.

## Advanced batch 6 limits (0.24.0-alpha)

- Invoicing/inventory/HR/POS/listings/careers/events/donations/
  memberships/loyalty are single-process in-memory domain cores:
  host owns persistence, auth, payments/charging, email delivery
  and UI. IDs and receipt/coupon numbers are process-local
  sequences (loyalty coupon codes are guessable — supply your own
  for public use; event check-in codes are bearer tokens).
- No currency conversion anywhere; totals group per currency.
  Invoicing HTML is print-ready, not a PDF generator; no tax-rate
  lookup. Inventory is one currency per service. HR has no
  payroll/holiday calendar/jurisdiction rules. POS records card
  amounts only (no gateway/fiscal integration). Listings search
  is a substring scan; careers resume checks are metadata-only.
  Donations/memberships compute fees/charges/proration as
  instructions — the host collects money. Recurring/renewal/
  dunning/expiry processing is pull-based (host schedules calls).
