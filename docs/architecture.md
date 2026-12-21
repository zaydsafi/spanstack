# Spanstack Architecture

## Vision (brief Parts 1–2)

Spanstack is designed as a 10-layer ecosystem: Studio IDE, Language, Runtime,
Core, Full-Stack Framework, Database, AI, Development tools, Data, and
Infrastructure — modular, hybrid, extensible, high-performance and
frontend-independent. Primary languages: Spanstack (planned), Python, Rust,
JavaScript and TypeScript. Initial technology choices: Python core, Rust
native engine via PyO3/Maturin, uv + Cargo workspaces, Tauri 2 + React for
Studio (later), pytest / Vitest / Playwright for testing, OpenAPI for API
docs, adapter-based databases and AI providers.

The ecosystem is built milestone by milestone (brief Part 27). A stable,
tested foundation comes first; no milestone is advertised before it is
implemented and verified.

## Phase 1 + Milestones 2–12 as built

```
spanstack/
├── packages/
│   ├── spanstack-core/      Application, lifecycle, config/profiles, DI, providers, context
│   ├── spanstack-http/      ASGI Request/Response, uploads, middleware suite, test client
│   ├── spanstack-routing/   Routing, groups, controllers/resources, binders, 404/405
│   ├── spanstack-validation/ Schema validation, 14-locale messages, JSON-Schema export
│   ├── spanstack-templates/ Autoescaping template engine, loaders, cache
│   ├── spanstack-database/  Connections/pooling, dialects, query + schema builders,
│   │                     transactions, migrations, seeders/factories
│   ├── spanstack-orm/       Models, relationships, eager loading, soft deletes, events
│   ├── spanstack-language/  Lexer/parser/AST, semantic + gradual types, interpreter,
│   │                     stdlib modules (incl. spanstack.ai), Python interop,
│   │                     Python codegen, diagnostics
│   ├── spanstack-auth/      Scrypt passwords, JWT + rotating refresh, API tokens, RBAC
│   ├── spanstack-frontend/  Adapters, static/SPA serving, dev proxy, styling manager;
│   │                     js/ holds the zero-dependency @spanstack/* SDKs (incl. ai)
│   ├── spanstack-ai/        Providers (mock-tested) + local offline provider, client,
│   │                     prompting, embeddings/vectors, RAG, agents/tools
│   ├── spanstack-studio/    Studio backend + web-mode IDE (files/editor/terminal/
│   │                     logs/git/debugger), token-auth local server
│   ├── spanstack-lsp/       LSP server (stdio) reusing studio editor services
│   ├── spanstack-visual/    Visual Development: document model, component
│   │                     library/blocks/themes, code generation, service
│   ├── spanstack-data/      Data Ecosystem: spreadsheet engine, formats
│   │                     (csv/tsv/json/xlsx/ods subset), analytics +
│   │                     query DSL, SVG charts, reports
│   ├── spanstack-runtime/   Native utilities + fallbacks, async concurrency,
│   │                     metrics/monitoring, process pool + supervisor, memory
│   ├── spanstack-queues/    Job queues (memory/SQLite; Redis/RabbitMQ PLANNED)
│   ├── spanstack-cache/     Cache (memory/file/SQLite/null; Redis/Memcached PLANNED)
│   ├── spanstack-mvc/       MVC: Model (ORM+rules), .spans View engine, Controller, Route facade
│   ├── spanstack-enterprise/ Enterprise: tenancy, SSO/MFA, RBAC/ABAC, audit,
│   │                     admin panel, monitoring/alerting, scaling
│   └── spanstack-cli/       spanstack new/dev/routes/doctor/test/migrate/seed/database/
│                         run/check/compile/repl/create/styling/openapi/ai/studio/lsp/visual/data/queue/start/workers/bench/tenant/audit/admin/sso/keys
├── apps/studio/          Tauri 2 + React/TS/Tailwind/Monaco desktop shell
│                         (source only, DESKTOP-BUILD-NOT-VERIFIED)
├── native/crates/
│   ├── spanstack-native/        PyO3 extension (maturin, abi3)
│   ├── spanstack-serialization/ Minimal JSON encoder/parser
│   ├── spanstack-watcher/       Directory snapshots + diffs
│   └── spanstack-compression/   Run-length compression
├── benchmarks/           Harness + 12 suites + RESULTS.md (measured, honest)
├── examples/             hello-world + blog (full MVC) + language (M4) +
│                         fullstack-vanilla/react/vue (M5) + ai-chat (M6) + visual-site (M8) +
│                         data-analytics (M9)
├── specifications/       language/SPEC.md (grammar, semantics, status table)
├── assets/               Connected-S logo (SVG, color + monochrome)
├── docs/                 Brand, architecture, feature status
└── .github/workflows/    Python + Rust CI (runs after a GitHub push)
```

Dependency direction is one-way and acyclic:
`spanstack-http` ← `spanstack-routing` ← `spanstack-core` ← `spanstack-cli`;
`spanstack-validation` and `spanstack-templates` are dependency-free and are
integrated by `spanstack-core`; `spanstack-database` is dependency-free
(stdlib `sqlite3`; PostgreSQL/MySQL drivers optional and lazy) and
`spanstack-orm` builds on it plus `spanstack-validation` for opt-in model
validation; `spanstack-language` is dependency-free (framework bridges
such as `spanstack.http` and `spanstack.ai` import lazily) and `spanstack-cli`
depends on it for `run/check/compile/repl`; `spanstack-ai` is
dependency-free (stdlib only; validation/database integration is
duck-typed/optional) and `spanstack-cli` depends on it for `spanstack ai ...`;
`spanstack-runtime` is independent and the Rust extension optional at
runtime. Controllers live in `spanstack-routing`
(the canonical tree has no controllers package). Route-level middleware
is request-level (`async def mw(request, next)`); application-level
middleware is ASGI (`app.add_middleware(...)`).

### Design decisions

- **ASGI-first.** `Application` is a standard ASGI callable (HTTP +
  lifespan). No bespoke HTTP protocol implementation.
- **Stdlib-first.** Zero runtime dependencies. The
  `spanstack dev` server is a stdlib `http.server` bridge to ASGI — fine for
  local development, not a production server. Production should use a real
  ASGI server (e.g. Uvicorn) behind Nginx/Caddy/etc.
- **Rust is optional.** Every native function has an identical Python
  fallback in `spanstack_runtime`; `SPANSTACK_DISABLE_NATIVE=1` forces it.
  Benchmarks (benchmarks/RESULTS.md) show where native wins and where
  the fallback/stdlib wins; neither is assumed faster.
- **Parameterized SQL only.** The query builder and ORM bind every
  value as a parameter and validate/quote identifiers per dialect;
  raw SQL helpers also take bound parameters. SQLite is the fully
  tested adapter; PostgreSQL was live-tested 2026-12-21 (local
  socket), MySQL dialect SQL is unit-tested, live-unverified.
- **Honest status.** Feature status lives in
  [feature-status.md](feature-status.md) using PLANNED / IN DEVELOPMENT /
  IMPLEMENTED / TESTED / PRODUCTION READY (brief §29.2). A directory or
  prototype does not mean a feature is complete.
- **Language pipeline.** Lexer → parser/AST → semantic + gradual type
  checking → optimizer (constant folding + dead-branch elimination,
  Milestone 10; `SPANSTACK_NO_OPTIMIZE=1` disables) → interpreter or
  Python codegen. The IR stage is PLANNED; both backends consume the
  AST and are equivalence-tested. Member access uses a per-node
  inline cache; class definitions are immutable once created. Flat
  modules inside `spanstack_language` (lexer/parser/ast_nodes/semantic/
  typesys/interpreter/codegen/stdlib/loader/diagnostics) rather than
  the canonical subpackage tree — simpler imports, same boundaries.
- **Frontend honesty.** Adapter status is TESTED-BUILT (npm-built
  2026-12-21, not in CI) vs TEMPLATE-ONLY vs
  PLANNED in the compatibility matrix (docs/frontend.md). JS SDKs are
  zero-dependency ESM with framework-free cores (node-tested) and thin
  React/Vue/Next/Nuxt layers; `@spanstack/*` is unpublished (npm scope
  unverified), so templates use `file:` dependencies. Auth tokens:
  short-lived stateless JWT access tokens + rotating, hashed,
  revocable refresh tokens; passwords scrypt-hashed.
- **AI honesty.** Provider adapters talk only through an injectable
  transport; tests use mocks, so live APIs are NOT verified and the
  provider matrix in docs/ai.md says so per provider. The default
  `local` provider is a deterministic offline stand-in (extractive RAG,
  hashed embeddings, scripted tool calls), never presented as a model.
  Keys come from environment variables only and are masked everywhere;
  retrieved RAG content is sanitized, delimited as untrusted, and cited.
- **Studio honesty.** Web mode is the tested, runnable IDE; the Tauri
  desktop shell in `apps/studio/` is source structured to build on a
  desktop machine and is marked DESKTOP-BUILD-NOT-VERIFIED until then.
  Both share the `spanstack-studio` backend; `spanstack-lsp` reuses its
  editor services (lsp → studio, never the reverse). Studio binds
  127.0.0.1 with a per-launch token and confines all paths to the
  workspace.
- **Visual honesty.** `spanstack-visual` is dependency-free; Studio mounts
  it at `/api/visual/*` (studio → visual, never the reverse) and the
  CLI drives the same service. The HTML code-generation target is
  TESTED-RUNNABLE; framework targets are COMPILE-CHECKED
  (built + strict-typechecked 2026-12-21; browser runtime unverified).
  Generated files carry a
  content-hash marker so regeneration never silently overwrites
  manual edits.
- **Data honesty.** `spanstack-data` is dependency-free and in-memory;
  XLSX/ODS/PDF are documented subsets, not full fidelity. Studio
  mounts it at `/api/data/*` (studio → data, lazy import so Studio
  starts without it), the CLI drives it as `spanstack data ...`, the
  language bridges it lazily as `spanstack.data`, and `@spanstack/data` is
  the JS client. Formula/DSL parsers are hand-written (no `eval`);
  imports reject XXE/zip-bomb shapes and CSV export neutralizes
  formula injection.
- **Runtime honesty.** Queues/cache ship memory+SQLite (file/null for
  cache); Redis/RabbitMQ/Redis-cache/Memcached/OpenTelemetry are
  PLANNED stubs. The worker supervisor serves through the stdlib dev
  server — simple deployments only; production uses a real ASGI
  server. Benchmarks are measured on one machine with methodology
  and losses reported; external frameworks were NOT RUN and no
  fastest-framework claim is made (docs/benchmarks.md).
- **No empty packages.** Only packages with real code and tests exist;
  the canonical monorepo tree (brief Part 26) grows as milestones land.

## Roadmap (brief Part 27)

1. Foundation — **Phase 1, built**
2. Backend Framework — **Milestone 2, built**
3. Database Ecosystem (ORM, migrations) — **Milestone 3, built**
4. Spanstack Language (lexer, parser, AST, interpreter) — **Milestone 4, built**
5. Full-Stack Ecosystem (auth, JS SDKs, frontend adapters, styling
   manager, generators, unified dev server) — **Milestone 5, built**
6. AI Ecosystem (providers, client, RAG, agents, CLI/language/JS
   integration) — **Milestone 6, built**
7. Spanstack Studio Foundation (web-mode IDE + LSP + Tauri shell source)
   — **Milestone 7, built** (desktop binary NOT verified)
8. Visual Development (website builder) — **Milestone 8, built**
   (backend/codegen/API/CLI; builder UI in Studio)
9. Data Ecosystem (spreadsheets, analytics, charts, reports) —
   **Milestone 9, built** (engine/API/CLI/language/JS/Studio UI;
   XLSX/ODS/PDF subsets, in-memory)
10. Advanced Runtime (native expansion, async, queues, cache, workers,
    monitoring, memory, optimizer, benchmarks) — **Milestone 10, built**
    (Redis/RabbitMQ PLANNED; external benchmarks NOT RUN)
11. Enterprise (multi-tenancy, SSO/MFA, RBAC/ABAC, audit, admin panel,
    monitoring/alerting, scaling) — **Milestone 11, built**
    (external IdPs mock-tested; SAML subset; LDAP/passkeys PLANNED)
12. Production Ecosystem (plugins, local registry/marketplace,
    deployment generators, docs site, compatibility matrix, release
    tooling/SBOM, final audit) — **Milestone 12, built** (alpha;
    hosted registry PLANNED; deploy templates STRUCTURAL)

Beyond 0.14.0-alpha everything is PLANNED: see docs/roadmap.md and
docs/known-limitations.md. Pre-public-launch gates (trademark/domain/
namespace/CI/hosting) remain open — docs/release-checklist.md.
