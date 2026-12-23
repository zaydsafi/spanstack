# Compatibility matrix

> **Human-maintained addendum (0.24.0-alpha, 2026-12-21).** The
> generated tables below lag recorded evidence in a few rows; where
> they conflict, this addendum and
> [support-policy.md](support-policy.md) win until the generator
> data in `spanstack_cli.compat` is updated and this file is
> regenerated (tracked in [release-checklist.md](release-checklist.md)).
>
> - **CI**: Python, Rust, and Frontend workflows are **green on the
>   private GitHub repo** (2026-12-21; Frontend run 50798652370, all
>   5 legs). Rows below saying CI is "unproven" / "never run" /
>   "no push authorized" are stale.
> - **Python**: CPython 3.13 on Linux is TESTED. 3.11/3.12 are the
>   declared floor and **best-effort** (no recorded full-suite run
>   pinned to them); 3.14+ and PyPy are not claimed.
> - **OS**: Linux x86-64 TESTED; macOS/Windows **best-effort**
>   (expected to port, no recorded CI run), not "planned" features.
> - **Rust**: stable toolchain + workspace crates TESTED
>   (`cargo test`, Rust CI green); native extension optional with
>   identical Python fallbacks; no MSRV declared, no wheels published.
> - **Node**: SDK tests and React 19/Vue 3.5/Next 16/Nuxt 4 template
>   builds TESTED (Frontend CI); no Node version floor published yet
>   (use a current LTS); browser matrix untested (best-effort).
> - **Databases**: SQLite TESTED; PostgreSQL 16.2 live-tested
>   locally (TCP/password/SSL unverified); MySQL/MariaDB SQL-tested,
>   live **not verified** (best-effort); others PLANNED.
> - **Versioning/deprecation**: see
>   [api-stability.md](api-stability.md) and
>   [deprecation-policy.md](deprecation-policy.md); the summary at
>   the bottom of this file remains accurate.

Machine-generated from `spanstack_cli.compat.COMPATIBILITY_MATRIX`
(`render_compatibility_markdown()`); edit the data, not this file.
Statuses: **TESTED** (tests ran) · **TESTED-MOCK** (mock transport
only) · **TEMPLATE-ONLY** (generated files asserted, never built) ·
**SUBSET** (partial implementation) · **STRUCTURAL** (generated,
never applied/deployed) · **PLANNED** (not implemented). A status
is never stronger than its evidence column.

## Python

| Item | Status | Evidence | Notes |
| --- | --- | --- | --- |
| CPython 3.13 (Linux) | TESTED | full pytest suite in this repo's venv (3.13) | the only interpreter with recorded test runs |
| CPython 3.11 / 3.12 | STRUCTURAL | requires-python >=3.11 in every package pyproject.toml | declared floor; no recorded 3.11/3.12 test run, CI unproven |
| CPython 3.14+ | PLANNED | no evidence | untested; do not claim |

## OS

| Item | Status | Evidence | Notes |
| --- | --- | --- | --- |
| Linux (x86-64 VM) | TESTED | all recorded test/benchmark runs |  |
| macOS / Windows | PLANNED | no CI run recorded | stdlib-only core should port; unverified |

## Database

| Item | Status | Evidence | Notes |
| --- | --- | --- | --- |
| SQLite (stdlib sqlite3, WAL) | TESTED | docs/database.md; spanstack-database/orm test suites |  |
| PostgreSQL (psycopg, optional) | TESTED | live-tested 2026-12-21 vs PostgreSQL 16.2 (local socket, env-gated tests) | TCP/password/SSL unverified |
| MySQL/MariaDB (pymysql, optional) | SUBSET | docs/database.md: SQL generation tested, live server NOT VERIFIED |  |
| SQL Server / Oracle / CockroachDB / MongoDB / Redis | PLANNED | docs/feature-status.md M3 |  |

## Frontend

| Item | Status | Evidence | Notes |
| --- | --- | --- | --- |
| Vanilla (zero-install example) | TESTED | examples/fullstack-vanilla end-to-end |  |
| React / Next.js / Vue / Nuxt adapters | TESTED | generated apps npm-installed/typechecked/built/HTTP-smoke 2026-12-21 (React 19, Vue 3.5, Next 16, Nuxt 4) | not built in CI; render tests skip without frameworks installed |
| Angular/Svelte/Solid/Astro/Remix/... adapters | PLANNED | feature-status M5: registry entries only |  |
| JS SDKs @spanstack/client, @spanstack/auth, @spanstack/ai | TESTED | node --test with mock fetch/websocket (M5/M6) | npm scope unverified, unpublished |
| Tailwind v4 / Bootstrap 5 styling manager | TESTED | built CSS verified 2026-12-21 (React+Tailwind, Vue+Bootstrap) |  |

## AI provider

| Item | Status | Evidence | Notes |
| --- | --- | --- | --- |
| local (offline stand-in) | TESTED | feature-status M6 | explicitly not a real model |
| OpenAI / Anthropic / Gemini / Mistral / Groq / Cohere / Ollama / LM Studio / llama.cpp / Hugging Face / OpenAI-compatible | TESTED-MOCK | feature-status M6: mock transport + recorded-shape contract tests; live APIs NOT VERIFIED |  |

## Studio

| Item | Status | Evidence | Notes |
| --- | --- | --- | --- |
| Web UI served by framework (HTTP API + JS) | TESTED | spanstack-studio tests; node-tested helpers | no real-browser test recorded |
| Desktop shell (Tauri 2 + React) | STRUCTURAL | frontend tsc+vite build verified 2026-12-21; Tauri binary not built (no WebKitGTK) |  |

## Studio browser

| Item | Status | Evidence | Notes |
| --- | --- | --- | --- |
| Chrome / Firefox / Safari / Edge | PLANNED | no browser-matrix test recorded | standard HTML/JS only; per-browser status unverified |

## Identity

| Item | Status | Evidence | Notes |
| --- | --- | --- | --- |
| OIDC + OAuth2 presets (Google/Microsoft/GitHub) | TESTED-MOCK | docs/enterprise.md: in-process mock IdP, no live IdP |  |
| SAML 2.0 SP | SUBSET | docs/enterprise.md: no canonicalization/encryption/metadata |  |
| LDAP / WebAuthn-passkeys | PLANNED | stubs raising NotImplementedError |  |

## Deployment

| Item | Status | Evidence | Notes |
| --- | --- | --- | --- |
| Docker image / docker-compose | STRUCTURAL | spanstack_cli.deploy generators + static lint; docker build NOT-RUN (no Docker in VM) |  |
| Kubernetes manifests / Helm chart | STRUCTURAL | M11 kubernetes_manifests + M12 generators; not cluster-tested |  |
| Terraform module | STRUCTURAL | M12 skeleton; no provider configured, not validated |  |
| Fly.io / Render / Railway / Procfile | STRUCTURAL | M12 generated configs; never deployed to those platforms |  |
| GitHub Actions / GitLab CI workflows | STRUCTURAL | M12 generated workflows; CI never run (no push authorized) |  |
| Backup/restore (SQLite + files tar) | TESTED | spanstack_cli.deploy round-trip tests with checksum verification |  |

## Advanced

| Item | Status | Evidence | Notes |
| --- | --- | --- | --- |
| GraphQL (spanstack-graphql) | TESTED | 0.15 package tests + examples/advanced HTTP | no subscriptions/interfaces/unions/SDL |
| OAuth2 social login (spanstack-oauth) | TESTED-MOCK | 0.15 recorded-shape transport fixtures | no live provider; id_token unverified |
| Mail SMTP (spanstack-mail) | TESTED-MOCK | 0.15 fake smtp_factory tests | no live SMTP |
| Storage local disk (spanstack-storage) | TESTED | 0.15 local tests incl. signed URLs |  |
| Storage S3-compatible | TESTED-MOCK | 0.15 SigV4 recomputed + mock transport | no live bucket |
| Search FTS5 (spanstack-search) | TESTED | 0.15 live SQLite FTS5 + LIKE fallback | term-AND/prefix only |
| i18n 14 locales (spanstack-i18n) | TESTED | 0.19 catalog/negotiation/plural/format tests | Gregorian only; starter translations |
| Image (spanstack-image) | SUBSET | 0.15 PNG-subset/EXIF/dimension tests | Pillow adapter TESTED-MOCK |
| API toolkit (spanstack-api) | TESTED | 0.15 middleware/health tests | idempotency store process-local |
| CLI make:* generators | TESTED | 0.15 generate+compile tests |  |
| Testing toolkit (spanstack-testing) | TESTED | 0.15 factory/snapshot/DB tests |  |
| Realtime channels (spanstack-realtime) | TESTED | 0.16 WS/SSE integration + JS client tests | single-process in-memory broker |
| Notifications (spanstack-notifications) | TESTED | 0.16 channel/inbox/preference tests | SMS/push TESTED-MOCK |
| Payments/Stripe (spanstack-payments) | TESTED-MOCK | 0.16 mock transport + signed webhook fixtures | no live charges |
| Passkeys/WebAuthn (spanstack-passkeys) | SUBSET | 0.16 synthetic authenticator ceremonies | none + packed self-attestation only |
| QR encoder (spanstack-qr) | TESTED | 0.16 spec-table vectors | no decode |
| Money (spanstack-money) | TESTED | 0.16 Decimal/allocation/format tests | FX bring-your-own |
| Workflow (spanstack-workflow) | TESTED | 0.16 guard/audit/store tests |  |
| Import/export (spanstack-importexport) | TESTED | 0.16 streaming/report tests | JSON import whole-document |
| PWA (spanstack-pwa) | TESTED | 0.16 manifest/SW node --check tests | push TESTED-MOCK, no payload encryption |
| UI kit (spanstack-ui) | TESTED | 0.16 render/a11y tests | no hydration |
| Analytics (spanstack-analytics) | TESTED | 0.17 events/sessions/funnel/retention/privacy tests | in-memory aggregation |
| Experiments (spanstack-experiments) | TESTED | 0.17 bucketing/flags/z-test/chi-square known values | in-memory tracking |
| Error tracking (spanstack-errors) | SUBSET | 0.17 grouping/lifecycle/Sentry-envelope subset tests | not a Sentry server |
| Backup (spanstack-backup) | TESTED | 0.17 round-trip/checksum/encryption/rotation tests | stdlib crypto construction, unaudited |
| Chunked uploads (spanstack-uploads) | TESTED | 0.17 resume/checksum/expiry + JS client tests | single-process lock |
| Geo (spanstack-geo) | SUBSET | 0.17 geohash/distance/GeoJSON/SQLite radius tests | timezone coarse subset; spherical earth |
| Calendar (spanstack-calendar) | SUBSET | 0.17 RRULE/ICS/free-busy/DST tests | RRULE subset matrix in docs |
| SEO (spanstack-seo) | TESTED | 0.17 sitemap/robots/meta/JSON-LD/audit tests | audit takes caller facts |
| Form builder (spanstack-forms) | TESTED | 0.17 schema/render/wizard/CSRF/XSS tests | no client JS toggling |
| Admin generator (spanstack-admin) | TESTED | 0.17 CRUD/search/bulk/permission/audit tests | no built-in auth; supply permission callback |
| E-commerce (spanstack-commerce) | TESTED | 0.18 catalog/inventory/cart/coupon/tax/shipping/order tests | in-memory; no payments |
| Booking (spanstack-booking) | TESTED | 0.18 availability/slots/conflict/buffer/cancel tests | in-memory; same-day windows |
| LMS (spanstack-lms) | TESTED | 0.18 enrollment/progress/quiz/certificate tests | snapshot store; no content hosting |
| Helpdesk (spanstack-helpdesk) | TESTED | 0.18 ticket/SLA/assignment/CSAT tests | wall-clock SLA; pull-based breach |
| Social (spanstack-social) | TESTED | 0.18 follow/reaction/feed/block/privacy tests | in-memory; feed scan |
| Chat (spanstack-chat) | TESTED | 0.18 DM/group/receipts/typing/search/realtime-hook tests | in-memory; no E2E/attachments |
| Revisions (spanstack-revisions) | TESTED | 0.18 snapshot/diff/restore/blame/retention tests | whole-record snapshots |
| ETL (spanstack-etl) | TESTED | 0.18 connectors/mapping/checks/cursor/history tests | no parallelism/scheduling |
| ML-lite (spanstack-ml) | TESTED | 0.18 TF-IDF/NB/kNN/regression/recommend/metrics known values | classical ML only; dense, small lexicons |
| Spans tools (spanstack-spans-tools) | TESTED | 0.18 formatter idempotent on examples/linter/docgen tests | token-based formatter; name-based lint |
| CRM (spanstack-crm) | TESTED | 0.21 contacts/deals/activities/scoring/import-dedupe tests | in-memory; rule scoring only |
| Forum (spanstack-forum) | TESTED | 0.21 boards/threads/moderation/reputation/watch/search tests | in-memory; no spam tooling |
| Wiki (spanstack-wiki) | TESTED | 0.21 markdown XSS/revisions/backlinks/TOC/search/permission tests | markdown subset; linear search |
| Surveys (spanstack-surveys) | TESTED | 0.21 branching/token/results/export tests | in-memory; no weighting/cross-tabs |
| Kanban (spanstack-kanban) | TESTED | 0.21 fractional order/WIP/checklist/activity tests | in-memory; archive-only |
| Reviews (spanstack-reviews) | TESTED | 0.21 ratings/votes/moderation/aggregate/report tests | verified flag caller-asserted |
| Media library (spanstack-media) | TESTED | 0.21 registry/variant-plan/usage/alt-text/storage tests | variant metadata only, no image processing |
| Rules engine (spanstack-rules) | TESTED | 0.21 DSL/trace/priority/conflict tests | actions are trusted host callables |
| Webhooks (spanstack-webhooks) | TESTED-MOCK | 0.21 signing/retry/DLQ/verify tests, mock transport | TESTED-MOCK; no real network |
| Privacy center (spanstack-privacy) | TESTED | 0.21 consent/export/deletion/retention tests | cookie unsigned; not a compliance claim |
| Invoicing (spanstack-invoicing) | TESTED | 0.24 totals/payments/credit/aging/recurring/html tests | in-memory; HTML not PDF |
| Inventory (spanstack-inventory) | TESTED | 0.24 movements/transfer/FEFO/valuation/stocktake tests | in-memory; one currency |
| HR (spanstack-hr) | TESTED | 0.24 org/leave/attendance/documents tests | in-memory; no payroll |
| POS (spanstack-pos) | TESTED | 0.24 shifts/split-pay/refund/receipt/Z tests | card recorded only |
| Listings (spanstack-listings) | TESTED | 0.24 search/geo/favorites/inquiry/expiry tests | in-memory; substring scan |
| Careers (spanstack-careers) | TESTED | 0.24 jobs/pipeline/alerts/resume-meta tests | metadata only |
| Events (spanstack-events) | TESTED | 0.24 capacity/holds/waitlist/check-in/revenue tests | in-memory; bearer codes |
| Donations (spanstack-donations) | TESTED | 0.24 campaign/pledge/fee/receipt/refund tests | in-memory; no charging |
| Memberships (spanstack-memberships) | TESTED | 0.24 lifecycle/proration/dunning/MRR tests | host collects charges |
| Loyalty (spanstack-loyalty) | TESTED | 0.24 earn/redeem/tier/expiry/coupon/ledger tests | sequential coupon codes |

## MVC

| Item | Status | Evidence | Notes |
| --- | --- | --- | --- |
| spanstack-mvc Model/View/Controller | TESTED | 0.22 spanstack-mvc package tests | Model/View/Controller base classes |
| .spans view engine (layouts/sections/escaped output) | TESTED | 0.22 ViewEngine tests; generated-project home/hello/posts pages | @view/@extends/@section/@yield, {{ }} escaping |
| Web resource routes (Application.mvc/mvc_resource, Route facade) | TESTED | 0.22 mvc_resource route tests | index/create/store/show/edit/update/destroy |
| make:model/controller/view/mvc generators | TESTED | 0.22 spanstack-cli generator tests (paths, dry-run/force, scaffolds) | make:mvc writes model+controller+views+routes snippet |
| spanstack new MVC default + --api legacy | TESTED | 0.22 spanstack-cli new-project tests (MVC structure/routes, --api legacy) | default new is MVC (0.22); --api keeps the previous style |

## Templates

| Item | Status | Evidence | Notes |
| --- | --- | --- | --- |
| Ready-made templates CLI (spanstack templates / new --template) | TESTED | 0.23 registry/generation/CLI tests (MVC layout, .spans shells); templates remain opt-in, default new is MVC (0.22), --api keeps the previous style | opt-in only; vendored standalone apps |
| SaaS template (workspaces/roles/mock billing) | TESTED | 0.23 generated MVC app tests + real-HTTP smoke | billing MOCK (FakeGateway); single-process |
| Store template (commerce storefront) | TESTED | 0.23 generated MVC app tests + real-HTTP smoke | no real payments; JSON document store |
| Booking template (slots/appointments) | TESTED | 0.23 generated MVC app tests + real-HTTP smoke | resource timezones; single-process |
| LMS template (courses/quizzes/certificates) | TESTED | 0.23 generated MVC app tests + real-HTTP smoke | text lessons; starter content |
| Helpdesk template (tickets/SLA/CSAT) | TESTED | 0.23 generated MVC app tests + real-HTTP smoke | in-app notifications only |
| Social template (feed/follow/mentions) | TESTED | 0.23 generated MVC app tests + real-HTTP smoke | fan-out on read; no media uploads |

## Versioning, deprecation, LTS

Semver policy (applies from 1.0.0; alpha rules until then):
- MAJOR: breaking public API changes. MINOR: backward-compatible
  features. PATCH: backward-compatible fixes.
- Alpha (0.x.0-alpha): minor bumps may break APIs; every break must be
  called out in CHANGELOG.md so `spanstack upgrade check` can surface it.
  No stability promise is made for alpha releases.
- Public API = documented names in package `__all__` / docs. Anything
  underscore-prefixed, or in a module marked internal, may change.
- Deprecation: a public API is deprecated for at least one MINOR
  release (with a runtime warning + CHANGELOG note naming the
  replacement) before removal in the next MAJOR (post-1.0) or next
  alpha minor (pre-1.0, still with the warning first where feasible).
- LTS: PLANNED. No LTS line exists yet; the first LTS decision is
  gated on 1.0.0 + the section 0.8 public-launch checks
  (trademark/domain/namespace/CI/hosting). Until then only the latest
  alpha is supported.


## Upgrading

Run `spanstack upgrade check --from <old> --to <new>`; it parses
CHANGELOG.md between the two versions and lists breaking /
migration notes (keyword heuristic over the changelog text,
so read the full entries it points at).
