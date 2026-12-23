# Changelog

## Unreleased

## 0.25.0-alpha — Developer Preview readiness

Release/developer guide P0+P1 (still alpha, not published):

- Installable slice: `spanstack` meta-package default = small chain
  (core/http/routing/mvc/cli, 11 packages), `spanstack[full]` = all
  82; CLI heavy features moved to extras. Packaging metadata for
  the chain. `scripts/release-check.py` builds wheels+sdists,
  checksums, SBOM, clean-venv install from wheels only, MVC app
  smoke (`--full` verifies all 83 distributions + doctor OK).
- Community/security: SECURITY/CONTRIBUTING/CODE_OF_CONDUCT
  refreshed, SUPPORT/GOVERNANCE, issue/PR templates, secret-scan
  script + workflow.
- Policies/docs: support matrix, API stability labels, deprecation
  policy, 6 ADRs, tested quickstart, README status/install first.
- Release engineering: manual-dispatch release workflow (dry-run
  default, OIDC trusted publishing prepared, no auto-publish),
  security + docs workflows. Publishing still needs registry
  accounts/trusted publishers, licence finalisation, trademark.
- CLI polish: help/descriptions everywhere, exit-code contract,
  actionable errors, doctor --json/--strict (optional ecosystem
  packages no longer fail a default install).

## 0.24.0-alpha — Advanced features batch 6

Ten new MVC-usable domain packages (82 Python total), stdlib-only,
global-first. Still alpha, not production-ready. Docs:
docs/advanced.md batch 6.

- Invoicing (line items/tax exact Decimal, payments, credit notes,
  aging, recurring, print-ready HTML), Inventory (warehouses,
  movements/transfers, batches/FEFO, valuation, stocktake),
  HR (org chart, leave, attendance, documents), POS (shifts,
  split payments/change, refunds, Z report), Listings (geo
  search, favorites, inquiries).
- Careers (jobs, applications pipeline, alerts), Events (ticket
  capacity/holds, waitlist, check-in codes), Donations
  (campaigns, pledges, fees, receipts), Memberships (trials,
  proration, dunning, entitlements, MRR), Loyalty (points
  lots/expiry, tiers, coupons, ledger).
- Example examples/advanced6 (invoicing + events, MVC .spans page).
- Honest limits: in-memory domain cores (host owns persistence/
  auth/charging/delivery); see docs/known-limitations.md.

## 0.23.0-alpha — MVC everywhere

MVC architecture applied across Spanstack projects (still alpha):

- Optional ready-made templates (saas/store/booking/lms/helpdesk/
  social) now generate MVC apps: `app/models`, `app/controllers`,
  `app/views/*.spans` page shells, `routes.py`, `public/css|js`;
  `spanstack-mvc` is vendored. Functionality, demo accounts, asset
  URLs and generated tests preserved (69 generated-app tests).
  Breaking layout change for generated apps: `backend/` and
  `frontend/` directories are gone.
- Examples spanstack-crud-app (Tasks) and spanstack-cms converted
  to the same MVC layout with `.spans` shells; standalone zips
  refreshed. CMS public site keeps its server-rendered templates;
  only the admin shell is a `.spans` view.
- hello-world is full MVC (JSON endpoints preserved, HTML pages
  added); advanced3/4/5 landing pages, fullstack-vanilla and
  ai-chat shells are `.spans` views. Remaining examples audited in
  examples/MVC-AUDIT.md (API/CLI/React/Vue/generated-output
  examples keep their shape and extensions, with reasons).

## 0.22.0-alpha — MVC architecture

Spanstack apps are MVC by default. New package `spanstack-mvc`
(72 Python total). Docs: docs/mvc.md. Still alpha.

- Model: ORM model + validation (string rules or Fields/Schema),
  validate-on-save, all/find_or_fail/create_validated/paginate.
- View: `.spans` pages (`@view` first line) with layouts/sections/
  yields, partials, components/slots, @if/@foreach/@csrf/@method,
  escaped `{{ }}`, raw `{!! !!}`, helpers url/asset/csrf/old,
  shared data/composers, compiled cache. Template engine gained
  allowlisted helper calls, include-with data and component tags.
- Controller: view/json/redirect/back/abort/validate, per-action
  middleware, DI. Routes: Route facade, app.mvc/mvc_resource,
  web resource CRUD, named routes + URL generation.
- CLI: `spanstack new` defaults to MVC structure
  (app/models, app/views/*.spans, app/controllers, routes, public);
  `--api` keeps the previous style; optional templates unchanged.
  New make:view and make:mvc; make:model/controller emit MVC
  scaffolds (legacy models/ dir kept outside MVC projects).
- Framework pages converted to .spans: shipped welcome/error/auth
  pages, admin panel shell, core debug error page; blog example is
  now full MVC. Other files keep their extensions (.py/.css/.js/
  .tsx/.html where they belong — audit in feature-status.md).
- Language checker/formatter/linter/docgen handle @view files
  gracefully (skipped/noted, not parsed as programs).

## 0.21.0-alpha — Advanced features batch 5

Ten new packages (71 Python total), stdlib-first, global-first.
Still alpha, not production-ready. Docs: docs/advanced.md.

- CRM (contacts/companies, deals pipeline, activities, notes/tags,
  explainable lead scoring, import dedupe), Forum (boards/threads,
  moderation, reputation, watch notifications, search hooks), Wiki
  (XSS-safe markdown, revisions, backlinks, TOC, search,
  permissions), Surveys (polls, branching, anonymous/token
  responses, results/export), Kanban (fractional drag order,
  labels/checklists/WIP limits/activity).
- Reviews (ratings, verified flag, helpful votes, moderation,
  Bayesian aggregates, abuse reports), Media library (registry,
  folders/tags, variant plans, usage tracking, alt-text checks),
  Rules engine (condition DSL, actions, trace, priority/conflicts),
  Webhooks (HMAC signing, retries/backoff/DLQ, inbound verification;
  TESTED-MOCK transport), Privacy center (consent, cookie state,
  export/deletion workflows, retention).
- Example examples/advanced5 (CRM pipeline + kanban board).
- Honest limits: in-memory domain cores (host owns persistence/
  auth/delivery); see docs/known-limitations.md.

## 0.20.0-alpha — Optional ready-made templates

Six OPTIONAL full-stack app templates (opt-in only; default
`spanstack new` unchanged). `spanstack templates` lists them;
`spanstack new <name> --template <id>` generates a complete app whose
frontend and backend are both built with Spanstack, standalone via
vendored framework + `python3 run.py`. Docs: docs/templates.md.
Still alpha, not production-ready.

- Templates: saas (workspaces/teams/roles, dashboard, settings, mock
  billing via payments FakeGateway, notifications), store (commerce
  catalog/cart/coupons/checkout/orders + admin), booking (services/
  resources/availability/slot picker/cancel/admin schedule), lms
  (courses/lessons/enrollment/progress/quizzes/certificates),
  helpdesk (tickets/agent queue/internal notes/SLA/CSAT), social
  (profiles/follow/feed/likes/comments/bookmarks/mentions).
- Shared shell: auth (scrypt/JWT/refresh), validation, SQLite
  persistence, security headers/CORS/rate limiting, brand UI with
  language switcher en/es/ar/fa + RTL, seeded demo option
  (SPANSTACK_SEED_DEMO=1), generated tests included.
- Honest limits: mock billing, single-process, JSON document store,
  bootstrap admin role, in-app notifications only.

## 0.19.0-alpha — Global release

Spanstack is a global framework, built for developers everywhere.
English is the default locale; Pashto/Dari are supported among 14
locales, not the headline. Docs: docs/global.md. Still alpha.

- i18n + validation messages: 14 locales (en es fr de pt ru ar ur
  hi zh ja tr fa ps), CLDR plurals, fallback chains, RTL detection,
  completeness checker CLI. Starter/draft translations.
- Money: 67 world currencies, 14-locale formatting.
- Geo: 141 timezone boxes / 140 IANA zones, 70-country reference.
- ML sentiment lexicons: es/fr/de/ar added (en/es/fr/de/ar/fa/ps).
- Templates/Studio: en default, language switchers, dir=rtl
  handling, `@spanstack/i18n` JS SDK.

- Frontend CI: `.github/workflows/frontend.yml` (matrix
  react/vue/next/nuxt/sdk, node 24) + `scripts/ci-frontend.sh` generate
  each template with the CLI, npm-install, typecheck and build it; the
  sdk leg installs react/vue/jsdom (`--no-save`) so the render tests
  run instead of skipping, and fails if they skip. All five legs pass
  locally and in CI (Frontend run #1 green 2026-12-21, 50798652370).
  `node_modules/` and the JS workspace lockfile are now gitignored.

## 0.18.0-alpha — Advanced features batch 4

Ten new domain packages (61 total), stdlib-first, honest labels; still
alpha, not production-ready, not published. Docs: docs/advanced.md.

- E-commerce (`spanstack-commerce`, TESTED): catalog/variants/SKU,
  inventory reservations, cart, coupons, tax/shipping calculators,
  checkout totals with Money (half-up, exact), order lifecycle/events.
- Booking (`spanstack-booking`, TESTED): resources, availability
  windows/overrides/blackouts, slots, conflict detection with
  buffers/capacity, cancellation policy, reminders, .ics export.
- LMS (`spanstack-lms`, TESTED): courses/modules/lessons, enrollment
  capacity/waitlist/prerequisites, progress, quizzes, certificates.
- Helpdesk (`spanstack-helpdesk`, TESTED): tickets, SLA timers,
  assignment, canned replies, internal/public messages, CSAT.
- Social (`spanstack-social`, TESTED): follows/private requests,
  reactions, bookmarks, mentions, feed, blocks/mutes, privacy.
- Chat (`spanstack-chat`, TESTED): DM/group, read receipts, typing,
  reactions, edit/delete, search, realtime hooks.
- Revisions (`spanstack-revisions`, TESTED): snapshots, field/text
  diff, restore, blame/history, retention, SQLite store.
- ETL (`spanstack-etl`, TESTED): CSV/JSON/NDJSON/SQLite connectors,
  schema mapping, quality checks/quarantine, cursors, run history.
- ML-lite (`spanstack-ml`, TESTED): TF-IDF, naive Bayes, sentiment
  en/fa/ps, kNN, linear regression, recommendation, metrics.
- Spans tools (`spanstack-spans-tools`, TESTED): .spans formatter
  (idempotent), linter, Markdown doc generator.

## 0.17.0-alpha — Advanced features batch 3

Ten new packages (51 total), stdlib-first, honest labels; still alpha,
not production-ready, not published. Docs: docs/advanced.md.

- Analytics (`spanstack-analytics`, TESTED): events/pageviews,
  sessions, funnels, retention cohorts, UTM, privacy modes
  (IP anonymize, DNT, cookieless), dashboard aggregates, SQLite store.
- Experiments (`spanstack-experiments`, TESTED): A/B/n, deterministic
  bucketing, flag targeting/rollout, exposure/conversion, z-test and
  chi-square vs known values.
- Error tracking (`spanstack-errors`, TESTED; Sentry ingest SUBSET):
  capture, breadcrumbs, fingerprint grouping, lifecycle/regression,
  alert hooks, ASGI middleware.
- Backup (`spanstack-backup`, TESTED): SQLite/file snapshots, SHA-256
  manifest, retention rotation, encrypted archives, verified restore, CLI.
- Chunked uploads (`spanstack-uploads`, TESTED): resumable protocol,
  per-chunk/total checksums, expiry, storage protocol, JS client.
- Geo (`spanstack-geo`, TESTED; timezone SUBSET): haversine/bearing,
  geohash, bbox, point-in-polygon, GeoJSON, SQLite radius queries.
- Calendar (`spanstack-calendar`, SUBSET): RRULE subset expansion,
  iCalendar import/export, free-busy, reminders.
- SEO (`spanstack-seo`, TESTED): sitemap/index, robots.txt,
  meta/OG/Twitter, JSON-LD, audit checks.
- Form builder (`spanstack-forms`, TESTED): declarative schema,
  rendering, validation, wizard, conditional fields, CSRF, submissions.
- Admin generator (`spanstack-admin`, TESTED): model-driven CRUD,
  search/filter/sort/paginate, bulk actions, permissions, audit.
- Example `examples/advanced3` (analytics + forms + admin).

## 0.16.0-alpha — Advanced features batch 2

Ten new packages (41 total) + `@spanstack/realtime` JS SDK, stdlib-first,
honest labels; still alpha, not production-ready, not published.
Docs: docs/advanced.md.

- Realtime (`spanstack-realtime`, TESTED): public/private/presence
  channels, auth callback, presence roster, WS + SSE, JS client with
  reconnect/backoff. Broker single-process in-memory.
- Notifications (`spanstack-notifications`, TESTED; SMS/push
  TESTED-MOCK): channels, inbox API, preferences, queued hook.
- Payments (`spanstack-payments`, TESTED-MOCK): checkout, subscriptions,
  invoices, refunds, Stripe adapter, signed/idempotent webhooks,
  FakeGateway. No real keys or charges.
- Passkeys (`spanstack-passkeys`, SUBSET): WebAuthn ceremonies,
  none + packed self-attestation, ES256/RS256, clone detection,
  synthetic authenticator. No x5c/tpm/MDS trust.
- QR (`spanstack-qr`, TESTED): byte-mode encoder V1-10, EC L/M/Q/H,
  SVG/PNG/terminal. Decode not claimed.
- Money (`spanstack-money`, TESTED): Decimal money, 20 currencies
  incl. AFN, allocation, en/fa/ps formatting, FX interface.
- Workflow (`spanstack-workflow`, TESTED): guards/hooks/audit/SQLite,
  Mermaid/DOT diagrams.
- Import/export (`spanstack-importexport`, TESTED): streaming
  CSV/NDJSON + JSON, validation report/dry-run/error rows.
- PWA (`spanstack-pwa`, TESTED; push TESTED-MOCK): manifest/SW
  generators, offline fallback, VAPID helpers. No payload encryption.
- UI kit (`spanstack-ui`, TESTED): accessible components, brand CSS
  dark/light, showcase page.
- Example `examples/advanced2`; doctor now checks 41 packages.

## 0.15.0-alpha — Advanced features batch

Nine new packages (31 total), stdlib-first, honest labels; still alpha,
not production-ready, not published. Docs: docs/advanced.md.

- GraphQL (`spanstack-graphql`, TESTED): schema/resolvers, query+mutation,
  variables, fragments, @skip/@include, validation, introspection subset,
  HTTP mount + playground. No subscriptions/interfaces/unions/SDL.
- OAuth2 social login (`spanstack-oauth`, TESTED-MOCK): code+PKCE,
  Google/GitHub presets, state/nonce, userinfo, account linking.
  id_token unverified; no live provider contacted.
- Mail (`spanstack-mail`, TESTED-MOCK): SMTP/array/log, mailables,
  queue hook, password-reset/verify emails. No live SMTP.
- Storage (`spanstack-storage`): local TESTED (signed URLs, traversal
  defence), S3-compatible TESTED-MOCK (SigV4/presigned), upload validation.
- Search (`spanstack-search`, TESTED): SQLite FTS5 bm25/highlight/filters
  + LIKE fallback, model hooks.
- i18n (`spanstack-i18n`, TESTED): catalogs, Accept-Language negotiation,
  plurals, number/date formatting, en/fa/ps samples. Gregorian only.
- Image (`spanstack-image`, SUBSET): detect/dimensions, JPEG EXIF strip,
  PNG-subset resize/thumbnail, PPM/BMP, Pillow adapter TESTED-MOCK.
- API toolkit (`spanstack-api`, TESTED): versioning, idempotency keys,
  request-id + JSON access log, health probes.
- CLI generators `make:controller|model|migration|resource|policy|job|
  mail|notification|test` with --dry-run (TESTED, generated code compiles).
- Testing (`spanstack-testing`, TESTED): FakerLite, factories, snapshots,
  DB refresh/rollback, assertions.
- Example `examples/advanced`; doctor now checks 31 packages.

## 0.14.0-alpha — Hardening: templates & live tests

CI is green on the private GitHub repo (Python + Rust workflows,
2026-12-21). This pass upgraded honest statuses with real evidence;
still alpha, not production-ready, not published.

- Frontend templates TESTED-BUILT: generated React 19.3.1/Vite 8.4.5,
  Vue 3.5.48, Next 16.5.3 and Nuxt 4.7.1 apps were npm-installed,
  typechecked (TypeScript 6.0.3; TS 7 blocked by vue-tsc/@volar),
  built and HTTP-200 smoke-served. Tailwind v4 (React) and Bootstrap
  5.3.9 (Vue) verified in built CSS. React hooks/Vue composables have
  real render tests (jsdom; skip when frameworks absent). Fixes:
  preserveSymlinks for file: SDKs, Next Turbopack root, Nuxt 4 layout,
  strict-TS template fixes, @spanstack/react peer ^18 || ^19.
- Visual codegen COMPILE-CHECKED: React/Next/Vue/Nuxt/Angular/Svelte
  outputs all built + strict-typechecked from a representative
  document (9 codegen bugs fixed: JSX repeat syntax, typed props,
  brace escaping, unused helpers, Angular standalone, Svelte 5
  syntax, …). Browser runtime of generated apps unverified.
- PostgreSQL LIVE-TESTED vs real 16.2 (user-local, Unix socket):
  env-gated live tests for database + ORM (migrations, CRUD,
  transactions, relationships); 4 live-found bugs fixed (URL query
  options, boolean adaptation, where_json, PK introspection). MySQL
  live tests ready but no server available — still live-unverified.
- AI: recorded-shape contract tests for all 11 provider adapters
  (request/response/streaming/error). Still LIVE-NOT-VERIFIED (no keys).
- Studio frontend tsc + vite build verified (tsconfig references fix);
  Tauri binary still not built (no WebKitGTK/icons in VM). Docker
  build still NOT-RUN (no Docker/Podman in VM).

## 0.13.0-alpha — Rename to Spanstack

The framework was renamed from NEXORA to **Spanstack** on 2026-12-21
because the NEXORA name was found heavily taken in software. Spanstack
(*span* + *stack*) was availability-checked on PyPI/npm/GitHub/`.dev`/
`.io` the same day; that is not trademark clearance — an attorney search
is still required before public launch.

- All packages renamed `spanstack-*` (Python), crates `spanstack-*`
  (Rust), SDKs `@spanstack/*` (JS), CLI command `spanstack`, Studio is
  Spanstack Studio, env-var prefix `SPANSTACK_`, config directory
  `.spanstack/`.
- Language renamed Spanstack with the short file extension **`.spans`**.
- New Connected-S (span-bridge) logo in the same palette, with
  monochrome variant; slogan, colors and typography unchanged.
- Version bumped 0.12.0-alpha -> 0.13.0-alpha across Python packages,
  CLI, Rust workspace, JS SDKs and the desktop app source. Still alpha,
  not production-ready, not published; CI not yet proven.

## 0.12.0-alpha — Milestone 12 (Production Ecosystem, final milestone)

Version bumped from 0.11.0-alpha across all Python packages (now 22),
the CLI, the Rust workspace and the JavaScript SDK packages. Still
alpha — not production-ready, not published; see
docs/release-checklist.md for the path to 1.0 and the pre-public-launch
gates (trademark/domain/namespace/CI/hosting, all still open).

- `spanstack-plugins` (new): manifest, discovery (entry points + local),
  lifecycle with rollback, hooks with priority + error isolation,
  permission contract enforced at registration (not a sandbox),
  settings, sample plugins, `spanstack make:plugin`, `spanstack.plugins`
  language module.
- `spanstack-registry` (new): local/private registry server
  (publish/yank/search/download/stats, immutability, checksum + HMAC
  signing, API keys) and client (install with semver resolution,
  conflict report, lockfile); marketplace model + Studio Market view
  and `/api/marketplace/*`. Hosted public registry PLANNED.
- Deployment: generators for Docker/compose, Kubernetes/Helm,
  Terraform, CI (GitHub/GitLab), Fly/Render/Railway/Procfile —
  STRUCTURAL templates, docker build NOT-RUN; env validation, deploy
  check/plan lint, rollout plans, backup/restore round-trip.
- Documentation: `spanstack docs build` static site (sidebar/search/
  dark-light/API reference/link + example checks), getting-started,
  FAQ, known-limitations, roadmap guides.
- Compatibility matrix (machine-generated) + `spanstack upgrade check`.
- Release management: atomic bump, conventional-commit changelog,
  notes, artifacts + SHA256SUMS + SPDX SBOM + local signing,
  pre-release validation, support matrix, release checklist.
- Final ecosystem audit: secrets/unsafe-pattern/dependency scan with
  reviewed allowlist, all-examples smoke, CLI help audit, README and
  feature-status final. Doctor checks 22 packages.

All 12 milestones are implemented at alpha quality. Everything beyond
is PLANNED — see docs/roadmap.md and docs/feature-status.md.
Trademark/domain/namespace NOT checked or cleared.

## 0.11.0-alpha — Milestone 11 (Enterprise)

Version bumped from 0.10.0-alpha across all Python packages (now 20),
the CLI, the Rust workspace and the JavaScript SDK packages.

- `spanstack-enterprise` (new, stdlib-only): multi-tenancy (registry,
  subdomain/header/path/JWT/API-key resolution, contextvars context,
  row-level scoped store + guard, database-per-tenant SQLite router,
  schema-per-tenant SQL dialect-tested only, quotas/flags/branding,
  tenant cache/file/job helpers; cross-tenant leak tests).
- Identity: OIDC code+PKCE with RS256-pinned ID-token validation and
  OAuth2 presets (TESTED-MOCK, in-process mock IdP — no live IdP);
  SAML 2.0 SP SUBSET (XXE rejected; no canonicalization/encryption/
  metadata); SCIM 2.0 provisioning; TOTP MFA + recovery codes;
  session management. LDAP/WebAuthn PLANNED stubs.
- Security: RBAC hierarchy/wildcards/tenant scope, ABAC
  deny-overrides, API keys (hash-only/scopes/expiry/IP/rotation), IP
  CIDR middleware, ChaCha20+HMAC field encryption with key rotation
  (unaudited, not AES/Fernet), secrets providers (vault mock-tested),
  password policy, lockout, CSP builder, signed webhooks, data
  classification.
- Audit/compliance: append-only hash-chained log with tamper
  detection, middleware, change diffs with redaction, export,
  retention prune with anchor; GDPR consent/export/erasure;
  compliance checklist report (not a certification).
- Admin panel (Part 15): model registration, branded dashboard,
  CRUD/search/filter/sort/pagination, relation/choice forms, bulk
  actions, CSV/XLSX export, role-gated, audit-integrated,
  users/roles/tenants/settings (in-memory record store).
- Monitoring/scaling: SLO/error-budget + burn alerts, alert engine
  + channels, status page, W3C traceparent + spans + OTLP-shaped
  export (mock), log query; scaling config validation, replica
  failover, distributed rate limiter, load test, capacity plan,
  Kubernetes manifest templates (STRUCTURAL, not cluster-tested).
- CLI `tenant/audit/admin/sso/keys`; doctor checks 20 packages;
  `spanstack.enterprise` language module + example;
  `examples/enterprise-saas`. Trademark/domain/namespace NOT checked
  or cleared (§0.8).

Everything beyond Milestone 11 is PLANNED — see docs/feature-status.md.

## 0.10.0-alpha — Milestone 10 (Advanced Runtime)

Version bumped from 0.9.0-alpha across all Python packages (now 19),
the CLI, the Rust workspace and the JavaScript SDK packages.

- Native expansion: 20 Rust utilities with identical Python fallbacks
  (crc32, slugify, LZ77, dumps_json, escape_json_string, parse_csv,
  html_escape, url encode/decode, base64, cosine, vector_top_k,
  groupby_aggregate, plus earlier checksum/word_count/sum_squares/
  RLE); `SPANSTACK_DISABLE_NATIVE=1` forces fallback; stale builds fall
  back per-function.
- `spanstack_runtime.concurrency`: structured task groups, timeouts,
  shielding, channels, semaphore, rate limiter, async pool,
  background tasks with drain, async file I/O, loop-lag monitor,
  sync/async bridge.
- `spanstack-queues` (new): memory/SQLite backends, priority/delay/
  retries/DLQ/cron/unique keys, worker, `spanstack queue` CLI.
  Redis/RabbitMQ PLANNED stubs.
- `spanstack-cache` (new): memory LRU+TTL/file/SQLite/null, tags,
  counters, stampede protection, stale-while-revalidate, HTTP cache
  middleware. Redis/Memcached PLANNED stubs.
- Process pool + worker supervisor: `spanstack start --workers N`
  (SO_REUSEPORT, health checks, restart backoff, SIGTERM drain),
  `spanstack workers status`.
- Monitoring: metrics registry + Prometheus exposition, `/metrics`,
  `/health/live|ready`, request metrics + trace-id middleware.
  OpenTelemetry PLANNED.
- Language optimizer: constant folding + dead-branch elimination
  (runtime errors never folded away), `optimize=`/`SPANSTACK_NO_OPTIMIZE`,
  member inline cache. Memory tooling + bounded-cache audit +
  streaming CSV/JSON export.
- HTTP/startup: dev-server keep-alive verified, chunked bodies,
  TCP_NODELAY, quiet mode; JSONResponse native encoder option
  (byte-identical; faster on small payloads, slower on medium/large here); lazy CLI
  imports (~127ms → ~27ms for `import spanstack_cli.main`).
- Benchmark suite `benchmarks/` + `spanstack bench` CLI; RESULTS.md
  from an actual full run with wins and losses. External-framework
  comparison NOT RUN (not installed); no fastest claim.
- Doctor checks 19 packages. Trademark/domain/namespace NOT checked
  or cleared (§0.8).

Everything beyond Milestone 10 is PLANNED — see docs/feature-status.md.

## 0.9.0-alpha — Milestone 9 (Data Ecosystem)

Version bumped from 0.8.0-alpha across all Python packages (now 17),
the CLI, the Rust workspace and the JavaScript SDK packages.

- `spanstack-data` (new): dependency-free spreadsheet engine
  (Workbook/Sheet/Cell, dependency-ordered formula recalculation with
  Excel error codes, ~45 formula functions incl. SUMIF/VLOOKUP/
  INDEX/MATCH, merges/freeze panes, row/column insert/delete with
  formula shifting, data validation, conditional formatting, cell
  styles, dict JSON round-trip), formats (CSV/TSV/JSON tested;
  XLSX/ODS read+write as a documented SUBSET — sheets/formulas/basic
  styles/merges, no charts/macros/pivots inside files), analytics
  `Table` (filter/sort/join/melt/pivot/group-by/describe/correlation/
  histogram/outliers/cleaning, from_csv/from_json/from_sqlite/
  from_orm) with a safe query DSL (hand-written parser, no eval),
  SVG charts (15 types, brand palette, dark/light) plus Chart.js/
  ECharts config adapters (Plotly/Matplotlib PLANNED), and reports
  (branded HTML, multi-page PDF subset, XLSX, CSV bundle; cron
  schedule core with mailer hook). Import hardening: XXE/DOCTYPE
  rejection, zip-bomb limits, CSV formula-injection escaping.
  In-memory only — no streaming engine.
- Studio: `/api/data/*` API (import multipart/JSON-base64 with 10 MiB
  cap, workbook CRUD in workspace-confined `.spanstack/data/`, cell edit
  + recalculation, sheets, row/column structure, sort/filter,
  analytics, chart, report preview/download, export; 501 with a clear
  error when spanstack-data is absent, Studio still starts) and a Data
  view in the web UI (workbook picker/import, editable grid + formula
  bar, sheet tabs, analytics panel, chart builder, report builder;
  pure helpers node-tested, no real-browser test here).
- CLI: `spanstack data import/export/describe/query/pivot/chart/report/
  sheet`; doctor now checks 17 packages.
- Language: `spanstack.data` stdlib module (lazy bridge, zero hard
  dependencies) + `examples/language/data.spans`.
- JS: `@spanstack/data` SDK (zero-dependency ESM + .d.ts, typed errors;
  unpublished, npm scope unverified).
- Example: `examples/data-analytics` (deterministic sales dataset,
  SUM/SUMIF/VLOOKUP formula workbook, analytics/charts/reports with
  committed outputs). Admin generator remains PLANNED. Trademark/
  domain/namespace NOT checked or cleared (§0.8).

Everything beyond Milestone 9 is PLANNED — see docs/feature-status.md.

## 0.8.0-alpha — Milestone 8 (Visual Development)

Version bumped from 0.7.0-alpha across all Python packages (now 16),
the CLI, the Rust workspace, the JavaScript SDK packages and the
desktop app.

- `spanstack-visual` (new, stdlib-only): schemaVersion 1 document model
  (theme/pages/custom components/assets) with JSON-path validation
  errors, v0 migration, pure node patch ops (add/move/update/delete/
  duplicate), undo/redo history and version snapshots.
- Component library registry (layout/content/navigation/forms/
  feedback/data prop schemas + defaults), brand block templates
  (hero/features/pricing/login/dashboard-shell/blog-list), custom
  components (`custom:<id>` instances, prop substitution, slots;
  per-project + shared), 4 preset themes with design tokens resolving
  to CSS variables + dark variant.
- Code generation: HTML (**TESTED-RUNNABLE** complete site with form
  submit, data-binding fetch rendering and localStorage Bearer-token
  pattern), React/Next/Vue/Nuxt/Angular/Svelte
  (**GENERATED-STRUCTURAL**, golden-tested, not compiled here),
  Tailwind/Bootstrap styling variants for HTML+React (other targets
  report unsupported), component-per-file for React/Vue, generation
  reports with explicit unsupported features, and manual-edit
  preservation via content-hash markers (conflicts refused without
  force).
- `VisualService`: workspace-confined `.spanstack/visual/` storage —
  project/page CRUD, autosave + capped history with named versions
  and restore, asset upload validation (extension/size/magic),
  export zip / import JSON+zip with zip-slip protection.
- Studio API: `/api/visual/*` routes (components, projects, pages,
  patch, history, generate, export, import, assets, shared
  components/themes) behind the existing studio token, plain-JSON
  responses matching the existing API style. The drag-and-drop
  builder UI is a parallel workstream on this contract.
- CLI: `spanstack visual new/list/generate/export/import/serve`;
  doctor now checks 16 packages.
- Sanitization: per-target text/attribute escaping, URL scheme
  allowlist, style-value sanitization, script-injection tests.
- Example: `examples/visual-site` (landing + login + dashboard,
  custom component, form + data-bound stat/list; committed generated
  HTML/React/Vue). Trademark/domain/namespace NOT checked or cleared
  (§0.8).

Everything beyond Milestone 8 is PLANNED — see docs/feature-status.md.

## 0.7.0-alpha — Milestone 7 (Spanstack Studio Foundation)

Version bumped from 0.6.0-alpha across all Python packages (now 15),
the CLI, the Rust workspace and the JavaScript SDK packages.

- `spanstack-studio` (new): Studio backend — workspace/files with path
  confinement (traversal/absolute/symlink escapes rejected), editor
  services (diagnostics/symbols/completion/hover/definition/format),
  workspace search/replace + undo, structured logs, polling file
  watcher, PTY terminal sessions, task runner, git service
  (status/diff/stage/commit/branches/stash/blame, argv-only), and a
  `.spans` debugger (breakpoints, stepping, stack/locals, evaluate)
  via a new default-off interpreter debug hook. Token-authenticated
  local server (127.0.0.1 default; 401 / WS close 1008 unauthenticated).
- Web-mode IDE served by `spanstack studio` (zero-install vanilla ESM,
  brand dark/light themes): explorer, tabbed editor with highlighting
  and gutter breakpoints, problems/search/git/debug/settings views,
  terminal/logs/tasks panels, command palette, status bar.
- `spanstack-lsp` (new): stdio JSON-RPC language server (diagnostics,
  completion, hover, definition, symbols, formatting) reusing Studio
  editor services; `spanstack lsp` CLI. Doctor now checks 15 packages.
- `apps/studio`: Tauri 2 + React/TypeScript/Tailwind/Monaco desktop
  shell source (sidecar spawn of `spanstack studio`, least-privilege
  capabilities, brand theme, `.spans` Monarch tokenizer).
  **DESKTOP-BUILD-NOT-VERIFIED** — the build environment has no
  display/WebKitGTK/cargo-tauri and npm installs were not assumed;
  no desktop binary exists yet. See docs/studio.md.
- Python debugging, visual builder, database visual manager and
  Studio AI assistant remain PLANNED.

Everything beyond Milestone 7 is PLANNED — see docs/feature-status.md.

## 0.6.0-alpha — Milestone 6 (AI Ecosystem)

Version bumped from 0.5.0-alpha across all Python packages, the CLI,
the Rust workspace and the JavaScript SDK packages for this milestone.

- `spanstack-ai` (new, stdlib-only): provider adapters for OpenAI,
  OpenAI-compatible, Anthropic, Gemini, Mistral, Groq, Cohere, Ollama,
  LM Studio, llama.cpp and Hugging Face, plus a deterministic `local`
  offline provider (echo/extractive chat, hashed embeddings, scripted
  tool calls — explicitly not a real model). **No real API keys were
  available and no network calls were made: adapters are mock-tested
  against documented wire shapes and live behaviour is NOT verified.**
  Keys come from environment variables only and are masked in reprs,
  logs, audit entries and errors.
- `AIClient`: chat/stream/embed/structured output (JSON-schema subset +
  repair loop), retries with backoff, ordered fallbacks, typed errors,
  quota/rate-limit/concurrency guards, content-filter hooks, audit log,
  usage ledger (in-memory + SQLite) with configurable price table
  (zero by default) and daily-budget hard stop.
- Prompting (templates, conversation truncation, summarize/translate/
  classify/extract presets), embeddings (batching/cache, chunking,
  txt/md/json/csv loaders, dedupe ingest), in-memory + SQLite vector
  stores, and RAG (hybrid vector+BM25 retrieval, permission/rerank
  hooks, untrusted-content delimiting, `[n]` citations, recall@k).
- Agents + tools: traced agent loop (max steps/timeout/loop detection),
  safe calculator/datetime/text-stats built-ins, opt-in SELECT-only
  SQLite and allowlisted HTTP-GET tools, permission tags and
  sensitive-tool approval (deny by default), MCP-shaped tool export.
- CLI: `spanstack ai providers|models|chat|embed|rag ingest|rag ask|agent
  run|usage` (offline by default; `models --live` needs a key), doctor
  checks 13 packages + configured AI provider/key presence (values
  never printed). Local agent runs seed scripted tool calls for simple
  calculator/datetime/text-stats intents and disclose it.
- Language: `spanstack.ai` stdlib module (`chat`/`embed`/`providers`,
  lazy import, env-configured) + `examples/language/ai.spans`.
- JavaScript: `@spanstack/ai` zero-dependency ESM + `.d.ts` SDK (chat,
  SSE streaming async iterator, RAG ask, agent run, usage, typed
  errors; npm scope unverified/unpublished — `file:` usage).
- Example: `examples/ai-chat` (chat/stream/RAG/agent/usage endpoints,
  sample docs ingested at startup, brand UI importing the SDK from
  `/sdk`, demo mode labelled).
- Docs: `docs/ai.md` with the honest provider matrix (TESTED-MOCK vs
  LIVE-NOT-VERIFIED). LangChain/LlamaIndex/Haystack adapters remain
  PLANNED optional integrations.

Everything beyond Milestone 6 is PLANNED — see docs/feature-status.md.

## 0.5.0-alpha — Milestone 5 (Full-Stack Ecosystem)

Version bumped from 0.4.0-alpha across all Python packages, the CLI,
the Rust workspace and the JavaScript SDK packages for this milestone.

- `spanstack-auth` (new, stdlib-only): scrypt password hashing with
  rehash-on-login, JWT HS256 (alg-pinned, exp/nbf/iat), rotating
  refresh tokens hashed at rest with reuse revocation, API tokens
  (`nx_` prefix, abilities, last-used), RBAC roles/permissions tables
  + guards/policies, email verification and password-reset flows
  (signed, expiring, single-use; console/file/memory mailers — no SMTP
  claims), session-cookie login, login rate limiting, mountable
  `/api/auth` routes. Production requires `SPANSTACK_AUTH_SECRET`.
- Websockets + SSE: `@app.websocket` routes with auth hook, rooms/
  broadcast Hub, ASGI websocket scope handling, an RFC 6455
  implementation in the stdlib dev server, `SSEResponse` with
  heartbeat. Dev-proxy websocket relay remains unimplemented (1011).
- OpenAPI 3.1 generation from routes + validation schemas
  (`/openapi.json`, branded `/docs`), typed TypeScript client
  generation, `app.api_version()` helper.
- `spanstack-frontend` (new): adapter registry (React/Next.js/Vue/Nuxt/
  Vanilla template-level with real detect/dev/build commands;
  Angular/Svelte/Solid/Astro/Remix/Qwik/HTMX/… PLANNED registry
  entries), compatibility matrix, static/SPA serving with cache
  headers + traversal protection, ASGI dev proxy, `spanstack.toml`
  frontend config, Tailwind v3 / Bootstrap 5 styling manager
  (idempotent add/remove/check, conflict warnings, dry-run).
- JavaScript SDKs (zero-dependency ESM + `.d.ts`, `@spanstack/*`
  0.5.0-alpha, npm scope unverified/unpublished — `file:` usage):
  client (envelope unwrap, refresh-on-401 single-flight, idempotent
  retry, timeouts, typed errors, upload, websocket/SSE, forms, query
  cache core), auth state store, React hooks, Vue composables/plugin,
  Next.js server/browser helpers + middleware guard, Nuxt thin layer.
  Node test suite with mock fetch/websocket; React/Vue hook rendering
  is not tested (frameworks not installed).
- CLI: `create frontend`, `create fullstack`, `frontend
  detect|adopt|matrix`, `styling list|add|remove|check`, `openapi`,
  `generate:client`; unified `spanstack dev` (backend + frontend
  subprocess, prefixed logs, port/env coordination, graceful
  shutdown, `--backend-only/--frontend-only/--install`); doctor
  checks 12 packages + node/npm.
- Examples: `fullstack-vanilla` (zero-install, verified end-to-end),
  `fullstack-react`, `fullstack-vue` (template level).

Everything beyond Milestone 5 is PLANNED — see docs/feature-status.md.

## 0.4.0-alpha — Milestone 4 (Spanstack Language)

Version bumped from 0.3.0-alpha across all Python packages, the CLI
and the Rust workspace for this milestone.

- `spanstack-language` (new, zero dependencies): the original Spanstack
  programming language (`.spans`) — lexer (Unicode identifiers,
  string interpolation, spans), recursive-descent/Pratt parser with
  error recovery, typed AST with JSON dump, semantic analysis
  (scopes, hoisting, interface completeness, private access),
  gradual type checking (`List[T]`, `Dict[K,V]`, `T?` null-safety),
  tree-walking interpreter (classes/inheritance/structs/traits/
  enums/decorators, closures, pattern matching with guards,
  exceptions, async/await), standard library modules
  (`spanstack.math/string/json/http/time/random`), Python
  interoperability both directions (`import python:...`,
  `load_module` from Python), and a Python code-generation backend
  with interpreter-equivalence tests. Unified diagnostics with
  caret rendering and JSON output. Specification with grammar and
  implemented-vs-PLANNED table in `specifications/language/SPEC.md`;
  IR/native/JIT/WASM backends remain PLANNED and unclaimed.
- `spanstack-cli`: `run`, `check [--json]`, `compile [-o]`, `repl`;
  doctor checks all 10 packages; project generator scaffolds
  `app/hello.spans` with a language test.
- `examples/language`: hello, fibonacci, classes, collections,
  async/interop and errors examples (checked, run and compiled with
  identical output in tests), plus the brief §3.2 `UserController`
  written in Spanstack and served by the framework over HTTP.

Everything beyond Milestone 4 is PLANNED — see docs/feature-status.md.

## 0.3.0-alpha — Milestone 3 (Database Ecosystem)

Version bumped from 0.2.0-alpha across all Python packages, the CLI and
the Rust workspace for this milestone.

- `spanstack-database` (new): named connections with bounded pooling and
  health checks, `DATABASE_URL` parsing, read/write connection
  routing, SQLite adapter (fully tested), PostgreSQL/MySQL dialects
  with lazy optional drivers (SQL generation unit-tested; **live
  servers not verified** in this milestone), fully parameterized
  query builder (joins, groups, aggregates, pagination, upsert),
  schema builder, transactions with nested savepoints and locked-retry,
  migrations with batch history + checksum drift detection, seeders
  and deterministic factories.
- `spanstack-orm` (new): declarative models with typed fields and
  casting, mass-assignment protection, dirty tracking, timestamps,
  soft deletes, query scopes/pagination/chunking, relationships
  (belongs-to, has-one, has-many, many-to-many with pivot data,
  polymorphic morph relations), eager loading, model events/observers,
  optimistic locking, UUID/ULID primary keys, JSON field querying,
  opt-in validation on save, route-model binding.
- `spanstack-cli`: `migrate`, `migrate:rollback`, `migrate:status`,
  `migrate:fresh --force`, `make:migration`, `seed`, `database`;
  doctor checks all 9 packages; project generator scaffolds a model,
  migration and seeder.
- `examples/blog`: migrated from in-memory storage to SQLite via the
  ORM (Author/Post/Comment relationships, migrations + seeder, data
  persists across restarts); API/template behavior unchanged.

Everything beyond Milestone 3 is PLANNED — see docs/feature-status.md.

## 0.2.0-alpha — Milestone 2 (Backend Framework)

Version bumped from 0.1.0-alpha across all Python packages, the CLI and
the Rust workspace for this milestone.

- `spanstack-validation` (new): schema/field validation — string, integer,
  number, boolean, email, URL, date, list and nested schemas,
  required/required_if, custom sync and async rules, structured errors
  with field paths, defaults, unknown-key modes, JSON-Schema export,
  `validate_request`, localized messages (English, Dari, Pashto).
- `spanstack-templates` (new): autoescaping template engine (`{{ }}` /
  `{% %}`) with filters, conditionals, loops, includes, layout
  inheritance (extends/block/super), comments, whitespace control,
  dict/directory loaders with mtime caching and traversal protection.
- `spanstack-routing`: route groups, per-route middleware, regex
  constraints, optional parameters, subdomain matching, class-based
  controllers (`@action`), resource controllers with JSON envelopes and
  pagination, route-model binding hooks, handler dependency injection.
- `spanstack-http`: middleware suite (CORS, security headers, rate
  limiting, request logging, gzip, signed-cookie sessions, CSRF,
  maintenance mode), streaming/file/XML responses, multipart uploads
  with size limits, form parsing, ETag/304, content negotiation.
- `spanstack-core`: constructor-injection DI with interface binding and
  singleton/transient/scoped lifetimes, circular-dependency detection,
  service providers, request context, environment profiles, debug HTML
  error pages, maintenance mode, template/validation integration
  (422 envelope).
- `examples/blog`: blog with JSON API + template pages + CSRF form.
- Project generator scaffolds template + validation usage; `spanstack
  doctor` checks the new packages.

Everything beyond Milestone 2 is PLANNED — see docs/feature-status.md.

## 0.1.0-alpha — Phase 1 (Foundation)

- Monorepo foundation: uv Python workspace (5 packages) + Cargo workspace
  (4 crates), CI configuration for Python and Rust.
- `spanstack-core`: Application with startup/shutdown lifecycle, configuration
  and environment variables, service container / DI, logging, error
  handling, ASGI + lifespan integration.
- `spanstack-http`: Request/Response, JSON/text/HTML/redirect responses,
  headers, cookies, JSON error responses, middleware interface, in-process
  test client.
- `spanstack-routing`: decorator routing for GET/POST/PUT/PATCH/DELETE,
  dynamic path parameters with type conversion, named routes and URL
  generation, 404/405 handling, route listing.
- `spanstack-runtime`: native capability detection with identical Python
  fallbacks (checksum, slugify, word count, sum of squares, RLE
  compression, JSON helpers).
- Rust: `spanstack-native` PyO3 extension (maturin), `spanstack-serialization`
  (minimal JSON encoder/parser), `spanstack-watcher` (directory snapshots and
  diffs), `spanstack-compression` (run-length encoding).
- `spanstack-cli`: `--version`, `new` (project generator), `dev` (stdlib ASGI
  dev server), `routes`, `doctor`, `test`.
- `examples/hello-world` demo application.
- Brand identity applied in README/docs with the Connected-S SVG logo.

Everything beyond Phase 1 is PLANNED — see docs/feature-status.md.
