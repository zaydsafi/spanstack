# Spanstack Feature Status

Status values (brief §29.2): **PLANNED** · **IN DEVELOPMENT** ·
**IMPLEMENTED** · **TESTED** · **PRODUCTION READY**.
A directory or prototype does not mean a feature is complete. Nothing is
advertised beyond what is built and verified.

Last updated: Advanced batch 6 (2026-12-21), version 0.24.0-alpha (82 Python packages). Spanstack is a global framework — see global.md. CI green on private GitHub repo (Python + Rust + Frontend workflows); Frontend workflow green 2026-12-21 (run 50798652370).

## Phase 1 / Milestone 1 — Foundation

| Feature | Status |
| --- | --- |
| Monorepo: uv Python workspace + Cargo workspace | IMPLEMENTED, TESTED |
| `spanstack-core`: Application, config + env vars, lifecycle, logging, errors, DI container, ASGI + lifespan | IMPLEMENTED, TESTED |
| `spanstack-http`: Request/Response, JSON/text/HTML/redirect, headers, cookies, error responses, middleware interface, in-process test client | IMPLEMENTED, TESTED |
| `spanstack-routing`: `@app.get/post/put/patch/delete`, dynamic params with type conversion, named routes + URL generation, 404/405, route listing | IMPLEMENTED, TESTED |
| `spanstack-runtime`: native capability detection, Python fallbacks | IMPLEMENTED, TESTED |
| Rust crates: spanstack-native (PyO3), spanstack-serialization, spanstack-watcher, spanstack-compression | IMPLEMENTED, TESTED |
| CLI: `--version`, `new`, `dev`, `routes`, `doctor`, `test` | IMPLEMENTED, TESTED |
| Project generator (§28.8 structure, working home route) | IMPLEMENTED, TESTED |
| Dev server (stdlib ASGI bridge; no hot reload yet) | IMPLEMENTED, TESTED |
| Demo app `examples/hello-world` | IMPLEMENTED, TESTED |
| Brand identity in README/docs + Connected-S SVG logo | IMPLEMENTED |
| CI workflows for Python and Rust | IMPLEMENTED (not yet run — no GitHub push) |
| Trademark/domain/namespace clearance (§0.8) | PLANNED — not checked, not cleared |

## Milestone 2 — Backend Framework

| Feature | Status |
| --- | --- |
| `spanstack-validation`: schemas/fields (string, integer, number, boolean, email, URL, date, list, nested), required/required_if, custom sync+async rules, structured errors with field paths, defaults, unknown-key modes, JSON-Schema export, `validate_request`, localized messages in 14 locales | IMPLEMENTED, TESTED |
| `spanstack-templates`: `{{ }}`/`{% %}` engine — variables/dot/index access, HTML autoescaping (XSS-safe default, `\|safe`), filters, if/elif/else, for + loop vars, include, extends/block/super, comments, whitespace control, dict + directory loaders (traversal-safe), mtime cache, syntax errors with line numbers | IMPLEMENTED, TESTED |
| Controllers (§5.4): class-based `Controller`, `@action` routes, resource controllers (index/store/show/update/destroy, only/except), `ApiController` JSON envelopes + pagination, route-model binding hooks | IMPLEMENTED, TESTED |
| Middleware suite (ASGI): CORS (preflight/credentials), security headers (CSP/HSTS/…), rate limiting (429 + Retry-After), request logging + request IDs, gzip, signed-cookie sessions, CSRF double-submit, maintenance mode | IMPLEMENTED, TESTED |
| HTTP expansion: streaming responses, file download (+ single-range 206/416), multipart uploads with size limits (413), form parsing, ETag/If-None-Match 304, content negotiation (Accept q-values), XML responses, query multi-values | IMPLEMENTED, TESTED |
| Routing expansion: groups (prefix/middleware/name-prefix/subdomain), per-route middleware, regex constraints, optional parameters, subdomain matching + capture, bounded match cache | IMPLEMENTED, TESTED |
| DI expansion: constructor injection by type hints, interface→implementation binding, singleton/transient/scoped (per-request) lifetimes, circular-dependency detection, handler/controller parameter injection | IMPLEMENTED, TESTED |
| Lifecycle expansion: service providers (register/boot), request context (app/request contextvars), environment profiles (development/testing/production), debug HTML error pages, maintenance mode via config/env | IMPLEMENTED, TESTED |
| Example `examples/blog`: resource controller API + template pages + validation + CSRF form + middleware, in-memory repository | IMPLEMENTED, TESTED |
| Project generator now scaffolds template + validation usage | IMPLEMENTED, TESTED |

Known Milestone 2 limitations (honest status): rate limiting and sessions
are per-process (signed cookies, no server-side store); gzip buffers
streaming bodies; file ranges are single-range only; request bodies are
capped at 10 MiB by default (configurable); the template engine is
Jinja-like but not Jinja-compatible (no macros/imports/sandboxing beyond
private-attribute blocking); full authentication/authorization (§5.7,
Part 16) is **not** in this milestone — only session/CSRF primitives.

## Milestone 3 — Database Ecosystem

| Feature | Status |
| --- | --- |
| `spanstack-database` connections: named connections, bounded pooling + health checks, `DATABASE_URL` parsing (sqlite/postgres/mysql), read/write routing (reads to replicas, writes to primary) | IMPLEMENTED, TESTED |
| SQLite adapter (stdlib `sqlite3`, WAL, foreign keys on) | IMPLEMENTED, TESTED |
| PostgreSQL dialect/adapter (lazy optional `psycopg`) | IMPLEMENTED, **LIVE-TESTED** 2026-12-21 vs real PostgreSQL 16.2 (user-local pgserver, Unix socket): schema/introspection, CRUD/upsert/types/FK, transactions/savepoints, migrations, ORM relationships/eager/m2m — env-gated `SPANSTACK_LIVE_PG_URL` tests, skipped by default |
| MySQL/MariaDB dialect/adapter (lazy optional `pymysql`) | IMPLEMENTED, SQL generation TESTED — **live server NOT VERIFIED** (no user-local server route in VM; env-gated `SPANSTACK_LIVE_MYSQL_URL` tests ready) |
| SQL Server / Oracle / CockroachDB / MongoDB / Redis adapters | PLANNED |
| Query builder: fluent, fully parameterized (injection-tested), where variants/groups, joins, group/having, aggregates, pagination, bulk insert, upsert, identifier validation/quoting | IMPLEMENTED, TESTED |
| Schema builder: create/alter/drop, column kinds (int/bigint/string/text/bool/float/decimal/date/datetime/json/uuid/binary), PK/autoincrement, unique/composite indexes, foreign keys, defaults, timestamps, soft-delete column | IMPLEMENTED, TESTED (SQLite executed; PG/MySQL DDL string-tested) |
| Transactions: context manager, nested savepoints, rollback, isolation option, SQLite locked-retry with backoff, async wrapper | IMPLEMENTED, TESTED |
| Migrations: timestamped files (functions or `Migration` subclass), batch history, migrate/rollback/status/fresh (guarded), `make:migration`, checksum drift detection | IMPLEMENTED, TESTED |
| Seeders + factories (deterministic seeded fake data) | IMPLEMENTED, TESTED |
| `spanstack-orm` models: declarative typed fields + casting, table inference, fillable/guarded mass-assignment protection, dirty tracking, timestamps, `to_dict`/`to_json` | IMPLEMENTED, TESTED |
| ORM query: where/scopes/paginate/chunk, find/find_or_fail, first_or_create/update_or_create, bulk insert/update, JSON field querying | IMPLEMENTED, TESTED |
| Relationships: belongs-to, has-one, has-many, many-to-many (pivot attach/detach/sync + pivot columns), polymorphic morph-many/morph-to, lazy + eager loading (query-count tested), related create | IMPLEMENTED, TESTED |
| Soft deletes (global scope, with_trashed/only_trashed, restore, force delete), model events/observers with cancellation, optimistic locking (`StaleModelError`), UUID/ULID primary keys, opt-in validation on save, route-model binding | IMPLEMENTED, TESTED |
| CLI: `migrate`, `migrate:rollback`, `migrate:status`, `migrate:fresh --force`, `make:migration`, `seed`, `database` info; doctor checks 9 packages | IMPLEMENTED, TESTED |
| Example `examples/blog` on SQLite ORM (Author/Post/Comment, migrations + seeder, persistence across restarts); generator scaffolds model + migration + seeder | IMPLEMENTED, TESTED |
| Visual database manager (brief §9.3, Studio) | PLANNED (Milestone 7+) |

Known Milestone 3 limitations (honest status): PostgreSQL was
live-tested 2026-12-21 over a local Unix socket (trust auth); TCP/
password/SSL and MySQL live use remain unverified; drivers are
optional/lazy; no async
database driver (the async transaction wrapper wraps sync calls);
read/write routing is config-level (no automatic failover or
replication-lag handling); ORM delete does not cascade in Python
except many-to-many pivot detach — other cascades are database-level
foreign keys; query caching, sharding, full-text search and
read/write splitting beyond replica routing (brief §9.2) remain
PLANNED.

## Milestone 4 — Spanstack Language

| Feature | Status |
| --- | --- |
| `spanstack-language` lexer: Unicode identifiers, numbers (hex/binary/octal/underscores), single/double strings with `{expr}` interpolation, `//` `/* */` `#` comments, spans, SS1xxx diagnostics with hints | IMPLEMENTED, TESTED |
| Parser: recursive descent + Pratt expressions, error recovery (multiple diagnostics), optional semicolons, §3.2 syntax (module/import/class/async function/`-> Type`/dict literals/await/if without parens) | IMPLEMENTED, TESTED |
| AST: typed dataclass nodes with spans, visitor/walk, JSON dump (`node_to_dict`), golden tests incl. the §3.2 example | IMPLEMENTED, TESTED |
| Semantic analysis: module/class/function/block scopes, hoisting, undefined/redeclaration/const/break/return/await/duplicate-member/interface-completeness/private-access errors, symbol handling | IMPLEMENTED, TESTED |
| Gradual type checking: Int/Float/String/Bool/Null/Any/Void, `List[T]`, `Dict[K,V]`, `Optional[T]`/`T?` with null-safety + `if x != null` narrowing, inference, argument/return/condition/operator checks, unknown-type errors | IMPLEMENTED, TESTED |
| Interpreter: closures, classes/inheritance/`super`, structs, traits (single, via `extends`), interfaces (static), enums, decorators, `private` runtime enforcement, match (literal/binding/list/or patterns + guards), exceptions with typed catch, async/await + `gather`, recursion limit + Spanstack stack traces | IMPLEMENTED, TESTED |
| Builtins + stdlib modules `spanstack.math/string/json/http/time/random`; `spanstack.http` Response bridges to the framework | IMPLEMENTED, TESTED |
| Python interoperability: `import python:...` / `from python:... import`, Python classes + async functions + exceptions catchable with type names; `load_module` exposes Spanstack functions/classes/instances to Python; filesystem `.spans` imports with circular detection | IMPLEMENTED, TESTED |
| Compiler backend: AST → readable Python (`spanstack compile`), `# spanstack:line N` mapping comments, `main()` script behaviour; interpreter/codegen output equivalence tested on representative programs + all examples | IMPLEMENTED, TESTED |
| Diagnostics: unified severity/code/message/span/hint, terminal rendering with excerpt + caret, `spanstack check --json` | IMPLEMENTED, TESTED |
| CLI: `run`, `check [--json]`, `compile [-o]`, `repl` (persistent globals, multiline, echo); doctor checks 10 packages; generator scaffolds `app/hello.spans` + language test | IMPLEMENTED, TESTED |
| Examples `examples/language/*` incl. web `UserController` (§3.2 pattern) served by the framework, verified over HTTP | IMPLEMENTED, TESTED |
| Language specification with grammar + implemented/PLANNED table | IMPLEMENTED (`specifications/language/SPEC.md`) |
| IR/lowering stage, source maps beyond line comments | PLANNED (design note in SPEC); optimization passes IMPLEMENTED, TESTED in Milestone 10 (below) |
| Native / WebAssembly / AOT / JIT backends | PLANNED — not claimed (brief §3.4) |
| User generics, union types, dict destructuring patterns, operator overloading, extension methods, full reflection, in-language DI, doc-comment extraction, multiple traits, early-return null narrowing | PLANNED |
| LSP server / Studio language integration | PLANNED (Milestone 7; JSON diagnostics now) |
| Direct Spanstack↔Rust FFI | PLANNED (Rust via Python/PyO3 today) |

Known Milestone 4 limitations (honest status): typing is gradual
(covariant collections, unifying different types degrades to `Any`,
interface checks are method existence not signature compatibility,
nested class members degrade to `Any`); codegen `?.`/`??` may
double-evaluate the left operand, `private` is not enforced in
compiled output, member/index assignment as a nested expression is
unsupported in compiled output, top-level await wraps the program in
`_spanstack_main`; `//` after a value followed by operand-like text is
floor division, not a comment. No language performance claims.

## Milestone 5 — Full-Stack Ecosystem

| Feature | Status |
| --- | --- |
| `spanstack-auth`: scrypt password hashing (salt, constant-time verify, rehash-on-login; pbkdf2 fallback), JWT HS256 alg-pinned (exp/nbf/iat/jti, tamper + alg-none rejected), rotating refresh tokens hashed at rest with reuse revocation, API tokens (`nx_`, abilities, last-used), RBAC roles/permissions + guards/policies, email verification + password reset (signed, expiring, single-use), session-cookie login, login rate limiting, mountable `/api/auth` routes, production secret required | IMPLEMENTED, TESTED |
| Websockets: `@app.websocket` routes, auth hook, rooms/broadcast Hub, ASGI scope handling, RFC 6455 in stdlib dev server (real-socket tested); SSE `SSEResponse` + heartbeat | IMPLEMENTED, TESTED (dev-proxy websocket relay NOT implemented — closes 1011) |
| OpenAPI 3.1 from routes + validation schemas, `/openapi.json` + `/docs`, typed TypeScript client generation, `app.api_version()` | IMPLEMENTED, TESTED |
| `spanstack-frontend` Python: adapter registry + detection, compatibility matrix, static/SPA serving (cache headers, traversal protection), ASGI dev proxy (HTTP), `spanstack.toml` frontend config | IMPLEMENTED, TESTED |
| Frontend adapters React / Next.js / Vue / Nuxt / Vanilla: SDKs + generator templates | **TESTED-BUILT** 2026-12-21: generated React 19.3.1/Vite 8.4.5, Vue 3.5.48, Next 16.5.3, Nuxt 4.7.1 apps npm-installed, typechecked, built and HTTP-200 smoke-served; Frontend CI workflow (matrix react/vue/next/nuxt/sdk, `scripts/ci-frontend.sh`) added 2026-12-21, all legs pass locally and in CI (Frontend run #1 green 2026-12-21) |
| Frontend adapters Angular/Svelte/SvelteKit/Solid/Astro/Remix/Qwik/HTMX/Alpine/Stimulus/jQuery/WebComponents/Ember/Preact/Lit/Marko/Fresh/Analog/Redwood/Gatsby/TanStack | PLANNED (registry entries only) |
| JS SDKs `@spanstack/client` (envelope, refresh-on-401 single-flight, idempotent retry, timeout, typed errors incl. 422 fields, upload, websocket/SSE, forms, query cache), `@spanstack/auth` (state store, session restore), zero-dependency ESM + `.d.ts` | IMPLEMENTED, TESTED (`node --test`, mock fetch/websocket) |
| `@spanstack/react` hooks / `@spanstack/vue` composables / `@spanstack/next` helpers+guard / `@spanstack/nuxt` thin layer | IMPLEMENTED, TESTED incl. real React/Vue render tests (jsdom; committed tests skip when frameworks absent, proven in scratch 2026-12-21) |
| Styling manager: Tailwind v4 (CSS-first) + Bootstrap 5.3 first-class | IMPLEMENTED, TESTED-BUILT: Tailwind utilities and Bootstrap classes verified in built CSS (React+Tailwind, Vue+Bootstrap, 2026-12-21) |
| Other styling frameworks (Bulma/UnoCSS/MUI/shadcn/DaisyUI/…) | PLANNED (registry + clear refusal) |
| Generators: `create frontend` (5 frameworks × styling × TS/JS), `create fullstack`, `frontend detect/adopt` | IMPLEMENTED, TESTED-BUILT for TS React/Next/Vue/Nuxt (+styling variants above); JS variants generation-tested only |
| Unified dev server: backend + frontend subprocess, prefixed logs, port/env coordination, `/api` proxy, graceful shutdown, `--backend-only/--frontend-only/--install`, missing-deps guidance | IMPLEMENTED, TESTED (fake-command orchestration + vanilla real-HTTP smoke) |
| Examples: `fullstack-vanilla` zero-install end-to-end; `fullstack-react`, `fullstack-vue` | Vanilla IMPLEMENTED, TESTED; React/Vue templates TESTED-BUILT via generator (examples themselves not separately npm-built) |
| Example `examples/spanstack-crud-app` (Spanstack Tasks): auth + owner-isolated task CRUD + search/filter/sort/pagination + validation + ORM/SQLite persistence + brand UI, one-command run | IMPLEMENTED, TESTED (pytest + real-HTTP smoke; dev-server example, not a production deployment) |
| Example `examples/spanstack-cms` (Spanstack CMS): public site/blog + admin panel, RBAC roles, posts/pages/taxonomy/media/comments/menus/settings/activity, XSS-safe Markdown, RSS/sitemap/SEO, one-command run | IMPLEMENTED, TESTED (pytest + real-HTTP smoke from standalone zip; dev-server example, not a production deployment) |
| `@spanstack` npm scope / PyPI names | NOT verified, NOT published — `file:` paths used |

Known Milestone 5 limitations (honest status): no MFA/passkeys/WebAuthn/
OAuth/SSO (later milestones); access JWTs are stateless (logout revokes
refresh tokens, not live access tokens); login rate-limit counter and
websocket Hub are per-process/in-memory; mailers are console/file/memory
(no SMTP); dev proxy does not relay websockets; dev-server websocket has
no permessage-deflate; upload progress is XHR-only in the JS client;
Next.js guard checks cookie presence, not validity; frontend templates
were npm-built in a 2026-12-21 hardening pass; a Frontend CI workflow
now builds them per push/PR (added 2026-12-21, first run green
run), so future framework majors get re-verified by CI.
TypeScript pinned 6.0.3 (vue-tsc/@volar do not support TS 7 yet).

## Milestone 6 — AI Ecosystem

| Feature | Status |
| --- | --- |
| `spanstack-ai` provider adapters: OpenAI, OpenAI-compatible, Anthropic, Gemini, Mistral, Groq, Cohere, Ollama, LM Studio, llama.cpp, Hugging Face (chat/stream/embed/list-models mapping, tools, vision input, structured flags; image/audio mapping on the OpenAI-compatible family) | IMPLEMENTED, **TESTED-MOCK** (injectable mock transport, documented wire shapes) — **live APIs NOT VERIFIED** (no real keys available; no network calls made) |
| `local` provider: deterministic offline stand-in (echo chat, extractive cited RAG answers, hashed token-overlap embeddings, scripted tool calls) | IMPLEMENTED, TESTED — explicitly **not a real model**; no model-quality claims |
| `AIClient`: chat/stream/embed/structured, retries with backoff, ordered fallbacks (pre-first-chunk for streams), typed errors, quota hook, token-bucket rate limit, concurrency cap, content-filter/output-validator hooks, audit log (prompts not logged unless opted in, then PII-redacted) | IMPLEMENTED, TESTED |
| Prompting: `PromptTemplate` ({var} + if/else), `Conversation` token-budget truncation + optional summarizer, preset builders (summarize/translate/classify/extract), structured output with JSON-schema-subset validation + repair loop (spanstack-validation schemas duck-typed) | IMPLEMENTED, TESTED |
| Embeddings + vectors: batching/cache `Embedder`, chunking, loaders (txt/md/json/csv/file/directory), content-hash dedupe ingest, `InMemoryVectorStore`, `SQLiteVectorStore` (cosine in Python, namespaces, metadata filters) | IMPLEMENTED, TESTED (small/medium corpora; no ANN index) |
| RAG: hybrid vector+BM25 retrieval, rerank/permission hooks, context token budget, untrusted-content sanitization + delimiters, grounded answers with `[n]` citations + sources, recall@k evaluation | IMPLEMENTED, TESTED (local extractive answers; real-model answer quality NOT evaluated) |
| Agents + tools: agent loop with trace/max-steps/timeout/loop detection/memory/structured final; built-in calculator (AST-safe)/datetime/text-stats, opt-in SELECT-only SQLite + allowlisted HTTP GET (SSRF guards); permission tags, sensitive-tool approval (deny by default); MCP-shaped `tools/list`/`tools/call`/JSON-RPC export | IMPLEMENTED, TESTED (MCP is shape compatibility, not a full MCP transport) |
| AI security (§10.4): env-only keys, secret masking/scrubbing in reprs/logs/audit/errors, PII redaction (email/Luhn card/SSN/phone), untrusted-content handling, tool allowlists | IMPLEMENTED, TESTED (PII scrubbing is best-effort, not a compliance guarantee) |
| Costs/budgets: usage ledger (in-memory + SQLite persistence), configurable price table (zero by default — no invented prices), daily budget hard stop, per-user usage | IMPLEMENTED, TESTED (token counts provider-reported or estimated ~4 chars/token) |
| CLI: `spanstack ai providers/models/chat/embed/rag ingest/rag ask/agent run/usage`; doctor checks 13 packages + configured provider/key presence (values never printed); missing-key/unknown-provider errors exit 2 | IMPLEMENTED, TESTED (offline; `models --live` is the only network path and needs a key) |
| Language: `spanstack.ai` stdlib module (`chat`/`embed`/`providers`, lazy `spanstack-ai` import, env-configured, local default) + `examples/language/ai.spans` | IMPLEMENTED, TESTED (interpreter + codegen) |
| JS SDK `@spanstack/ai`: zero-dependency ESM + `.d.ts`, chat/SSE-stream (async iterator)/ragAsk/agentRun/usage, typed errors | IMPLEMENTED, TESTED (`node --test`, mock fetch/SSE; npm scope unverified, unpublished) |
| Example `examples/ai-chat`: chat/stream(SSE)/RAG/agent/usage endpoints, sample docs ingested at startup, brand UI importing the SDK from `/sdk`, demo mode labelled | IMPLEMENTED, TESTED (TestClient + real-HTTP smoke, local provider) |
| LangChain / LlamaIndex / Haystack adapters | PLANNED (optional integrations; nothing depends on them) |
| External vector DBs / ANN indexes, PDF/office loaders, reranker models, multi-agent orchestration, full MCP transports, fine-tuning/batch APIs | PLANNED |

Known Milestone 6 limitations (honest status): live provider behaviour
is unverified — endpoints/model names/payloads may have drifted and
first live use is integration testing; the local provider's embeddings
are keyword-grade hashed projections and its RAG answers extractive, so
offline retrieval/answer quality says nothing about real models; the
SQLite vector store computes cosine in Python (no ANN); image/audio
methods are mapping-only (no multipart transport); usage-ledger totals
from a `UsageLedger` instance cover that instance's records (cross-
restart reporting queries the SQLite file, as the CLI/example do);
agent memory is in-process only.


## Milestone 7 — Spanstack Studio Foundation

| Feature | Status |
| --- | --- |
| `spanstack-studio` backend: workspace service (tree with ignore rules, CRUD, binary detection, settings/recents), path confinement (traversal/absolute/symlink escapes rejected, tested), polling file watcher → websocket events | IMPLEMENTED, TESTED |
| Editor services: language detection, diagnostics (.spans checker / Python compile+Ruff-if-present / JSON / TOML), symbols (.spans AST, Python ast), completion (keywords/builtins/stdlib/workspace), hover, go-to-definition, format (ruff for Python; basic for .spans), workspace find/replace + undo | IMPLEMENTED, TESTED |
| Web-mode IDE (`spanstack studio`, zero-install vanilla ESM + brand CSS): explorer, tabbed editor (highlighting, gutter breakpoints, dirty state), problems panel, search view, git panel, debug panel, settings (theme/font), command palette (Ctrl+P / Ctrl+Shift+P), status bar | IMPLEMENTED, TESTED (assets + APIs + JS helpers; no browser-render test) |
| Terminal: real PTY shell sessions over websocket (Linux), resize, Ctrl+C, restart, process-group kill; task runner (argv presets test/doctor/routes, streamed output, cancel) | IMPLEMENTED, TESTED |
| Logs panel backend: structured store, level/source/text filters, live stream | IMPLEMENTED, TESTED |
| Debugger for `.spans`: breakpoints, step over/into/out, pause/continue/stop, call stack, locals, evaluate; interpreter debug hook (default off) | IMPLEMENTED, TESTED |
| Python debugging (pdb adapter) | PLANNED — launching `.py` is an explicit error |
| Git integration: status/branch/ahead-behind, diff, stage/unstage, discard (confirmation-guarded), commit, log, branches create/switch, stash, blame (argv-only subprocess) | IMPLEMENTED, TESTED (temp repo) |
| `spanstack-lsp`: stdio JSON-RPC LSP — initialize/shutdown/exit, full-sync documents, publishDiagnostics, completion, hover, definition, documentSymbol, formatting | IMPLEMENTED, TESTED (subprocess protocol tests) |
| CLI `spanstack studio` / `spanstack lsp`; doctor checks 15 packages + git/node | IMPLEMENTED, TESTED |
| Security: 127.0.0.1 default bind, per-launch token required for all APIs/websockets (401 / WS close 1008), workspace confinement | IMPLEMENTED, TESTED |
| Tauri 2 desktop shell `apps/studio` | IMPLEMENTED; frontend **tsc + vite build VERIFIED** 2026-12-21 (npm install, dist built) — **DESKTOP-BUILD-NOT-VERIFIED**: no WebKitGTK in VM, no binary, icons not generated |
| Visual builder (Part 12) | Milestone 8 (below) |
| Database visual manager (§9.3), AI coding assistant in Studio, extensions marketplace | PLANNED (Milestone 9+) |

Known Milestone 7 limitations (honest status): the Studio frontend
compiles/builds (2026-12-21) but the Tauri binary has never been
built or run — first desktop build is integration work; web editor is textarea-based (no Monaco in web mode, no
minimap/multi-cursor); terminal rendering is plain text with ANSI
stripping (no VT emulation) in both UIs; debugger pause/stop land at
the next Spanstack statement and breakpoints don't fire inside evaluate;
`.spans` has no formatter yet; LSP documentSymbol is flat and sync
is full-document; Studio has no TLS/multi-user auth — the token URL
is a local credential (see docs/studio.md).


## Milestone 8 — Visual Development

| Feature | Status |
| --- | --- |
| `spanstack-visual` document model: schemaVersion 1 JSON (theme/pages/custom components/assets), validation with JSON-path errors, v0→v1 migration, import/export JSON | IMPLEMENTED, TESTED |
| Node patch ops (add/move/update/delete/duplicate, pure functions, locked/root guards), undo/redo history, version snapshots | IMPLEMENTED, TESTED |
| Component library registry: layout/content/navigation/forms/feedback/data prop schemas + defaults; block templates hero/features/pricing/login/dashboard-shell/blog-list (brand-styled) | IMPLEMENTED, TESTED |
| Custom components: `custom:<id>` instances, prop overrides, `{{prop}}` substitution, slots; per-project + shared library | IMPLEMENTED, TESTED |
| Themes: 4 presets (spanstack-dark/light, ocean, sunset), design tokens → CSS variables + dark variant, shared custom themes | IMPLEMENTED, TESTED |
| VisualService: workspace-confined `.spanstack/visual/` storage, project/page CRUD, autosave + history (named/restore/capped), asset upload (extension+size+magic, SVG script check), export zip / import JSON+zip (zip-slip rejected) | IMPLEMENTED, TESTED |
| Sanitization: text/attribute escaping, URL scheme allowlist, style-value sanitization; script-injection tests per target | IMPLEMENTED, TESTED |
| Code generation HTML: complete runnable site (per-page HTML, styles.css with variables + responsive breakpoints, app.js form submit + data-binding fetch + localStorage Bearer token) | IMPLEMENTED, TESTED-RUNNABLE (served; form/binding endpoints exercised against a test API) |
| Code generation React/Next/Vue/Nuxt/Angular/Svelte | IMPLEMENTED, **COMPILE-CHECKED** 2026-12-21: all six targets built + typechecked strict (Vite/React 19, Vue 3.5, Next 16, Nuxt 4, Angular 22 ngc strictTemplates, SvelteKit 3/Svelte 5 svelte-check) from a representative document; runtime/browser behavior not exercised; host scaffolding (entry/routing/CSS registration) still required |
| Styling variants Tailwind/Bootstrap class mapping (common styles + components, leftovers inline + warned) | IMPLEMENTED, TESTED for html+react; other targets report unsupported and generate CSS |
| Manual-edit preservation: content-hash marker per generated file, conflicts reported, overwrite only with force | IMPLEMENTED, TESTED |
| Generation report: written/unchanged/conflicts/unsupported/warnings (chart interactivity, tabs/modal state, Angular module wiring, …) | IMPLEMENTED, TESTED |
| Studio API `/api/visual/*` (components/projects/pages/patch/history/generate/export/import/assets/shared components/themes) behind the studio token | IMPLEMENTED, TESTED |
| Studio builder UI: Visual view in Studio web mode — drag-and-drop canvas (sandboxed iframe), palette/blocks, layers, schema properties, style panel, responsive preview (desktop/tablet/mobile/custom), theme manager, pages, undo/redo, autosave, version history, code view, custom-component save, assets | IMPLEMENTED, TESTED (pure model node tests + DOM-stub smoke; no real-browser test in this environment) |
| CLI `spanstack visual new/list/generate/export/import/serve`; doctor checks 16 packages | IMPLEMENTED, TESTED |
| Example `examples/visual-site` (landing + login + dashboard, custom component, form + bound stat/list; committed generated HTML/React/Vue) | IMPLEMENTED, TESTED |

Known Milestone 8 limitations (honest status): framework code
targets compile/typecheck (2026-12-21) but generated-app runtime
behavior in a browser is unverified and host scaffolding is required; charts render as static bars; tabs/modal
interactivity is wired only in the HTML target; Angular module and
routing wiring is not generated; Tailwind HTML uses the Play CDN and
Bootstrap HTML the CDN stylesheet; the builder canvas re-renders via
iframe srcdoc reload (scroll restored) and drag/drop was not exercised
in a real browser here. Trademark/domain/namespace
clearance (§0.8) remains PLANNED — not checked, not cleared.


## Milestone 9 — Data Ecosystem

| Feature | Status |
| --- | --- |
| `spanstack-data` spreadsheet engine: Workbook/Sheet/Cell, A1 refs/ranges/cross-sheet/named ranges, dependency-ordered recalculation, Excel error codes, merges/freeze panes/widths, insert/delete rows/columns with formula shifting, dict JSON round-trip | IMPLEMENTED, TESTED |
| Formula functions: SUM/AVERAGE/MIN/MAX/COUNT/COUNTA, SUMIF/COUNTIF/AVERAGEIF, IF/IFERROR/AND/OR/NOT/ISERROR, VLOOKUP/HLOOKUP/INDEX/MATCH, text (CONCAT/LEFT/RIGHT/MID/LEN/UPPER/LOWER/TRIM/FIND/SUBSTITUTE/TEXT/VALUE), math (ABS/ROUND/INT/MOD/POWER/SQRT/EXP/LOG/PI), date (DATE/YEAR/MONTH/DAY/TODAY/NOW) | IMPLEMENTED, TESTED |
| Data validation rules (list/whole/decimal/date/text_length/custom) + `validate()`; conditional formatting (cell_is/text_contains/formula/color_scale/data_bar) + per-cell style lookup; cell styles | IMPLEMENTED, TESTED |
| Formats CSV/TSV/JSON read+write with type inference; HTML/Markdown table export | IMPLEMENTED, TESTED |
| Formats XLSX/ODS read+write (sheets, formulas + cached values, basic styles, merges, freeze panes; own exports round-trip) | IMPLEMENTED, TESTED-SUBSET (no charts/images/macros/external links/pivots inside files; foreign-file features outside the subset are dropped) |
| Analytics `Table`: select/rename/filter/sort/limit/distinct/join/melt/pivot/rolling, group_by aggregations, describe/correlation/histogram/outliers, fillna/dropna/clean, from_csv/from_json/from_sqlite/from_orm | IMPLEMENTED, TESTED |
| Query DSL (`where/group by agg/sort/limit/select/distinct`, comparisons/and/or/not/in/contains/is null; hand-written parser, no eval) | IMPLEMENTED, TESTED |
| SVG charts: line/area/bar/hbar/grouped_bar/stacked_bar/pie/donut/scatter/bubble/histogram/heatmap/radar/candlestick/treemap, brand palette, dark/light themes, tooltips, escaped labels | IMPLEMENTED, TESTED |
| Chart.js / ECharts config adapters (`chartjs_config`, `echarts_config`) | IMPLEMENTED, TESTED (config generation; browser rendering not bundled) |
| Plotly / Matplotlib adapters | PLANNED |
| Reports: text/table/chart/KPI sections → branded HTML, multi-page PDF, XLSX, CSV bundle zip; cron-scheduled report core with mailer hook | IMPLEMENTED, TESTED (PDF SUBSET: built-in fonts, no annotations/embedded images beyond charts; schedule daemon/mail transport is host-app wiring) |
| Studio API `/api/data/*` (import multipart/JSON-base64, workbook CRUD, cell edit + recalculation, sheets, row/column structure, sort/filter table, analytics, chart, report preview/download, export) behind the studio token, workspace-confined `.spanstack/data/`, 501 when spanstack-data absent | IMPLEMENTED, TESTED |
| Studio Data view UI: workbook picker/import, editable grid + formula bar, sheet tabs, row/column insert/delete, sort/filter, conditional colors, validation messages, analytics panel, chart builder, report builder with preview/downloads | IMPLEMENTED, TESTED (pure model node tests + API tests; no real-browser test in this environment) |
| CLI `spanstack data import/export/describe/query/pivot/chart/report/sheet`; doctor checks 17 packages | IMPLEMENTED, TESTED |
| Language stdlib `spanstack.data` (load_csv/load_json/load_workbook/table/describe/query/group_by/pivot/chart/report, lazy bridge) + `examples/language/data.spans` | IMPLEMENTED, TESTED |
| JS SDK `@spanstack/data` (zero-dep ESM + .d.ts, typed errors, mock-fetch node tests) | IMPLEMENTED, TESTED (unpublished; npm scope unverified) |
| Example `examples/data-analytics` (deterministic sales.csv, SUM/SUMIF/VLOOKUP workbook, analytics/charts/reports, committed outputs) | IMPLEMENTED, TESTED |
| Import security: XXE/DOCTYPE rejection, zip entry/size/ratio limits, CSV formula-injection escaping, Studio filename sanitization + path confinement + 10 MiB import cap | IMPLEMENTED, TESTED |
| Admin generator (brief Part 15) | IMPLEMENTED in Milestone 11 (below) |

Known Milestone 9 limitations (honest status): workbooks/tables are
in-memory only (no streaming/out-of-core; Studio grid payloads cap at
500×100 per sheet with a truncated flag); XLSX/ODS/PDF are subsets as
marked above; no workbook version history or real-time collaboration;
grid drag-fill/multi-select/clipboard ranges are PLANNED. Trademark/
domain/namespace clearance (§0.8) remains PLANNED — not checked, not
cleared.


## Milestone 10 — Advanced Runtime

| Feature | Status |
| --- | --- |
| Native expansion: 20 Rust utilities (crc32/slugify/LZ77/dumps_json/escape_json_string/parse_csv/html_escape/url/base64/cosine/vector_top_k/groupby_aggregate + earlier checksum/word_count/sum_squares/RLE) with byte/semantics-identical Python fallbacks, `SPANSTACK_DISABLE_NATIVE=1`, stale-build per-function fallback | IMPLEMENTED, TESTED (parity tests; benchmarked — wins AND losses in benchmarks/RESULTS.md) |
| Async concurrency (`spanstack_runtime.concurrency`): structured task group, timeout scope, shielding, bounded channel, semaphore, token-bucket rate limiter, async pool, background task registry + drain, async file I/O, event-loop lag monitor, sync/async bridge | IMPLEMENTED, TESTED |
| `spanstack-queues`: memory + SQLite backends, priority/delay/ETA, retries (backoff+jitter), timeout, unique-key dedup, DLQ + retry-from-DLQ, visibility-timeout recovery, recurring cron, stats/events, CLI `queue work/stats/failed/retry/flush` | IMPLEMENTED, TESTED |
| Redis / RabbitMQ queue backends | PLANNED (protocol defined, stubs raise NotImplementedError) |
| `spanstack-cache`: memory LRU+TTL / file (atomic) / SQLite / null backends, tags, counters, stampede protection, stale-while-revalidate, HttpCacheMiddleware ETag/304, QueryCache ORM hook | IMPLEMENTED, TESTED (file/SQLite values pickled — own data only) |
| Redis-cache / Memcached backends | PLANNED (stubs) |
| Process pool (`@process_task`, timeout, restart-on-crash, max-tasks-per-child) + worker supervisor (`spanstack start --workers N` SO_REUSEPORT or port-per-worker, health checks, restart backoff, SIGTERM drain, state file; `spanstack workers status`) | IMPLEMENTED, TESTED (serves via stdlib dev server; production = real ASGI server) |
| Monitoring: metrics registry (counter/gauge/histogram, labels), Prometheus exposition, `/metrics` + `/health/live` + `/health/ready`, request metrics middleware, trace-id middleware (x-request-id/x-trace-id contextvar) | IMPLEMENTED, TESTED |
| OpenTelemetry export / distributed tracing spans / alerting | Span recorder + OTLP-shaped export + alerting IMPLEMENTED in Milestone 11 (mock shape, no collector contacted) |
| Language optimizer: constant folding (div-by-zero/type errors NOT folded, size-bounded), dead-branch elimination (literal conditions only), short-circuit preservation, `optimize=` API + `SPANSTACK_NO_OPTIMIZE=1`, member-access inline cache + MRO/member caching | IMPLEMENTED, TESTED (constant-heavy loop ~1.7x on benchmark machine; fib/loop/classes within noise) |
| Memory tooling (`spanstack_runtime.memory`): tracemalloc snapshot/diff, RSS/peak readers, deep-size estimator, leak-check test helper; bounded-cache audit (template LRU 128, embedding LRU 1024, route cache 1024, studio log ring, cache LRU+TTL); streaming CSV/JSON export | IMPLEMENTED, TESTED |
| HTTP/startup perf: dev-server keep-alive verified (real socket), chunked request bodies, TCP_NODELAY (~40ms/req Nagle stall removed), quiet mode; JSONResponse native encoder option (byte-identical; measured ~2x faster on small payloads, slower on medium/large — documented, not claimed as a universal win); lazy CLI subcommand imports (`import spanstack_cli.main` ~127ms/258 modules → ~27ms/88 modules on benchmark machine) | IMPLEMENTED, TESTED |
| Benchmark suite `benchmarks/` (harness: warmup/repetitions/p50/p95/p99/throughput/peak memory/machine specs; 12 suites http/routing/json/native/template/validation/orm/language/ai/data/queue/cache; `spanstack bench [suite] [--quick] [--json] [--results-md]`; RESULTS.md from an actual full run) | IMPLEMENTED, TESTED (harness unit tests; full run recorded) |
| External-framework comparison (Django/FastAPI/Flask/Starlette) | **NOT RUN** — not installed in this environment; no comparison numbers exist and no fastest-framework claim is made (harness note in docs/benchmarks.md) |
| CLI: `queue …`, `start --workers`, `workers status`, `bench`; doctor checks 19 packages | IMPLEMENTED, TESTED |

Known Milestone 10 limitations (honest status): queue/cache
distributed backends and OpenTelemetry are PLANNED stubs; sync queue
handler timeouts cannot kill the handler thread; the supervisor
serves through the stdlib ThreadingHTTPServer (GIL-bound, thread per
connection — throughput falls with concurrency in the benchmark
table); several native utilities measure slower than their Python
fallbacks/stdlib C implementations on this machine (RESULTS.md lists
them); benchmark numbers are one machine, one run, shared-CPU noise
included. Trademark/domain/namespace clearance (§0.8) remains
PLANNED — not checked, not cleared.


## Milestone 11 — Enterprise

| Feature | Status |
| --- | --- |
| Multi-tenancy (`spanstack-enterprise`): tenant registry (SQLite), resolution subdomain/header/path/JWT-claim/API-key, contextvars context + middleware (404 unknown / 403 suspended), row-level scoped store + ORM guard (unscoped raises), database-per-tenant SQLite router + provisioning callbacks, settings/branding/flags/quotas, tenant cache keys/file confinement/job tagging | IMPLEMENTED, TESTED (cross-tenant leak tests) |
| Schema-per-tenant SQL generation | IMPLEMENTED, dialect-tested only — NOT live-verified on PostgreSQL |
| OIDC authorization code + PKCE, discovery, token exchange (injectable transport), RS256-pinned ID-token validation (JWK RSA verify, iss/aud/exp/nonce; none/HS256 rejected); OAuth2 presets google/microsoft/github | TESTED-MOCK (in-process mock IdP; no live IdP contacted) |
| SAML 2.0 SP (AuthnRequest, response parse, Conditions/audience, RSA-SHA256 over SignedInfo, XXE rejected) | SUBSET — no XML canonicalization/encryption/metadata; use a vetted library in production |
| SCIM 2.0 user provisioning, TOTP MFA + recovery codes, session management (revoke/timeouts/concurrent eviction) | IMPLEMENTED, TESTED (in-memory stores; TOTP window replay not blocked) |
| LDAP / WebAuthn-passkeys | PLANNED stubs (raise NotImplementedError, not faked) |
| RBAC hierarchy/wildcards/tenant-scoped + ABAC deny-overrides; API keys (hash-only, scopes/expiry/IP/rotation); IP allow/deny CIDR; password policy; lockout; CSP builder; signed webhooks (replay window, retries/DLQ); data classification | IMPLEMENTED, TESTED |
| Field encryption at rest (ChaCha20 RFC 8439 + HMAC-SHA256 encrypt-then-MAC, versioned keys, rotation) | IMPLEMENTED, TESTED — unaudited, not AES/Fernet; prefer audited lib/KMS in production |
| Secrets providers env/file/vault-shaped HTTP | IMPLEMENTED, TESTED-MOCK (vault transport mocked) |
| Audit: append-only hash-chained log, tamper/deletion detection, middleware, ORM change diffs with redaction, query/export, retention prune with anchor; GDPR consent/export/erasure; compliance checklist report | IMPLEMENTED, TESTED (not a certification) |
| Admin panel (Part 15): model registration, branded dashboard, CRUD list/search/filter/sort/pagination, forms incl. relations/choices, bulk actions, CSV/XLSX export, role-gated, audit-integrated, users/roles/tenants/settings screens | IMPLEMENTED, TESTED (in-memory record store; no-checker = allow is dev-only) |
| Monitoring: SLO/error-budget + burn alerts, alert rules (threshold/rate/absent) + console/file/webhook/email channels, status page, W3C traceparent + span recorder + OTLP-shaped export, log query, dashboard data | IMPLEMENTED, TESTED (OTLP shape mock; no collector contacted) |
| Scaling: config validation, replica failover (mock health), pool presets, distributed rate limiter over shared cache (two-instance test), bounded load test, capacity plan, Kubernetes manifests | IMPLEMENTED, TESTED; manifests STRUCTURAL, NOT cluster-tested |
| CLI `tenant/audit/admin/sso/keys`; doctor checks 20 packages; `spanstack.enterprise` language module; `examples/enterprise-saas` | IMPLEMENTED, TESTED |

Known Milestone 11 limitations (honest status): external
IdPs/LDAP/vaults/Kubernetes are mock-tested or structural, never
live; SAML is a subset; field encryption is unaudited ChaCha20+HMAC;
SCIM/session/consent/admin stores are in-memory; schema-per-tenant
SQL is not live-verified on PostgreSQL; no compliance certification
is claimed. Trademark/domain/namespace clearance (§0.8) remains
PLANNED — not checked, not cleared.


## Milestone 12 — Production Ecosystem (final)

| Feature | Status |
| --- | --- |
| Plugin system (`spanstack-plugins`): manifest, entry-point + local discovery, install/enable/disable/uninstall/upgrade with rollback, hooks (lifecycle/request/model/CLI/Studio/visual/AI/admin) with priority + error isolation, permission declarations enforced at registration, settings, sample plugins, `spanstack make:plugin`, `spanstack.plugins` language module | IMPLEMENTED, TESTED (in-process; permissions are a contract, NOT a sandbox) |
| Package registry (`spanstack-registry`): publish/yank/search/download/stats, version immutability, checksum + HMAC signing, hashed API keys, file-backed storage, ASGI + stdlib HTTP server; client publish/search/install/list/update/remove with semver resolution, conflict report, lockfile, rollback | IMPLEMENTED, TESTED incl. real HTTP localhost publish-search-install; HMAC is shared-secret, not public-key |
| Hosted public registry / marketplace | PLANNED (needs hosting, domain, trademark clearance, moderation) |
| Marketplace: Studio Market view + `/api/marketplace/*` (browse/search/detail/install/installed/updates/reviews, token-auth, workspace-confined), categories/ratings/featured/trending from real local data, sanitized README | IMPLEMENTED, TESTED (API + node model; UI not exercised in a real browser; no fake catalog) |
| Deployment generators: Dockerfile/compose, Kubernetes + Helm, Terraform skeleton, GitHub/GitLab CI, Fly/Render/Railway/Procfile, env validation, secrets checklist, config diff, deploy check/plan lint, blue-green/canary plans, backup/restore round-trip | IMPLEMENTED, TESTED as generators; templates STRUCTURAL, never applied; docker build NOT-RUN (no Docker in build env) |
| Documentation site: `spanstack docs build` markdown to branded HTML, sidebar/search/dark-light, API reference via ast, link checker, code-example syntax check; getting-started/FAQ/known-limitations/roadmap guides | IMPLEMENTED, TESTED (markdown subset, not CommonMark) |
| Compatibility matrix (`docs/compatibility.md`, machine-generated) + semver/deprecation policy + `spanstack upgrade check` | IMPLEMENTED, TESTED (breaking-note detection is heuristic; LTS PLANNED) |
| Release management: atomic version bump (dry-run/apply/rollback), conventional-commit changelog, release notes, artifacts (sdist/wheel/JS tarballs), SHA256SUMS, SPDX SBOM, local HMAC/RSA signing, pre-release validation, support matrix, release checklist with gates | IMPLEMENTED, TESTED (wheel built + installed in clean venv + imported; signing is local tooling, not sigstore/GPG; nothing published) |
| Final audit: secrets scan (2 reviewed false positives allowlisted), unsafe-pattern review (pickle own-cache-only, exec in codegen tests), dependency inventory, all-examples smoke, CLI help audit | IMPLEMENTED, TESTED; findings in docs/known-limitations.md |
| CLI `package/plugin/make:plugin/registry/deploy/backup/docs/upgrade/release/audit-repo`; doctor checks 22 packages; `examples/marketplace-demo` | IMPLEMENTED, TESTED |

Known Milestone 12 limitations: still **alpha, not production-ready**;
no GitHub push (CI unproven), no PyPI/npm publish, no real deployment,
trademark/domain/namespace NOT checked or cleared (gate remains).

## Beyond Milestone 12 — PLANNED

| Area | Status |
| --- | --- |
| Public launch (trademark/domain/namespace/CI/hosting) | PLANNED — gates in docs/release-checklist.md |
| Live verification (PG/MySQL, AI providers, IdPs, Redis, LDAP, WebAuthn) | PLANNED |
| Desktop Studio binary, npm-built frontends, hosted registry | PLANNED |
| Language native/WASM/JIT, generics; gRPC; DB visual manager | PLANNED |

Full list: docs/roadmap.md. Consolidated limits:
docs/known-limitations.md.

Performance claims are limited to the measured results in
benchmarks/RESULTS.md (one machine, methodology in
docs/benchmarks.md). Spanstack has not been benchmarked against Django,
FastAPI, Flask or Starlette — they are not installed here — and no
fastest-framework claim is made (brief §4.4).

## Advanced features (0.15.0-alpha)

| Feature | Status |
| --- | --- |
| GraphQL (`spanstack-graphql`): schema/types/resolvers, query+mutation, variables, fragments, directives, validation, introspection subset, HTTP mount + playground | TESTED (incl. real HTTP via example) |
| OAuth2 social login (`spanstack-oauth`): code+PKCE, Google/GitHub presets, state/nonce, userinfo, account linking | TESTED-MOCK (no live provider; id_token unverified) |
| Mail (`spanstack-mail`): SMTP/array/log mailers, mailables/templates, queue hook, reset/verify emails | TESTED-MOCK (no live SMTP) |
| Storage (`spanstack-storage`): local disk + signed URLs, S3-compatible SigV4/presigned, upload validation | TESTED local; TESTED-MOCK S3 |
| Search (`spanstack-search`): SQLite FTS5 rank/highlight/filters + LIKE fallback, model hooks | TESTED (live SQLite) |
| i18n (`spanstack-i18n`): catalogs, negotiation/fallback, CLDR plurals, RTL, number/date formatting, 14 locales | TESTED (starter translations) |
| Image (`spanstack-image`): detect/dimensions, JPEG EXIF strip, PNG-subset resize/thumbnail, PPM/BMP, Pillow adapter | SUBSET, TESTED; Pillow TESTED-MOCK |
| API toolkit (`spanstack-api`): versioning, idempotency, request-id/JSON log, health probes | TESTED |
| CLI generators `make:*` (controller/model/migration/resource/policy/job/mail/notification/test, --dry-run) | TESTED (generated code compiles) |
| Testing (`spanstack-testing`): FakerLite, factories, snapshots, DB refresh/rollback, assertions | TESTED |
| Example `examples/advanced` (GraphQL+search+i18n+idempotency+health) | TESTED |

## Advanced features batch 2 (0.16.0-alpha)

| Feature | Status |
| --- | --- |
| Realtime (`spanstack-realtime` + `@spanstack/realtime`): public/private/presence channels, auth callback, presence roster, WS + SSE transports, JS reconnect/backoff | TESTED (incl. WS/SSE integration; broker single-process in-memory) |
| Notifications (`spanstack-notifications`): database/mail/SMS/push/broadcast channels, inbox API, preferences/opt-out, queued hook | TESTED; SMS/push TESTED-MOCK |
| Payments (`spanstack-payments`): checkout sessions, plans/subscriptions, invoices, refunds, Stripe adapter, signed + idempotent webhooks | TESTED-MOCK (no real keys/charges; FakeGateway for local dev) |
| Passkeys (`spanstack-passkeys`): WebAuthn ceremonies, challenge store, none + packed self-attestation, ES256/RS256, clone detection | SUBSET, TESTED with synthetic authenticator (no x5c/tpm/apple/android attestation, no MDS) |
| QR (`spanstack-qr`): pure-Python byte-mode encoder V1-10, EC L/M/Q/H, mask penalties, SVG/PNG/terminal | TESTED vs spec tables/vectors; decode NOT claimed |
| Money (`spanstack-money`): Decimal money, 67-currency world registry, allocation, 14-locale formatting, FX provider interface | TESTED (FX rates bring-your-own) |
| Workflow (`spanstack-workflow`): states/transitions/guards/hooks, audit trail, SQLite store, Mermaid/DOT diagrams | TESTED |
| Import/export (`spanstack-importexport`): streaming CSV/NDJSON + JSON import, validation report/dry-run/error rows, mapped export | TESTED (JSON import loads whole document) |
| PWA (`spanstack-pwa`): manifest + service-worker generators, offline fallback, head tags, VAPID/push helpers | TESTED (SW node --check; push TESTED-MOCK, no aes128gcm encryption) |
| UI kit (`spanstack-ui`): accessible server-rendered components, brand CSS dark/light, showcase page | TESTED (render + a11y assertions) |
| Example `examples/advanced2` (realtime + notifications + UI kit) | TESTED |

## Advanced features batch 3 (0.17.0-alpha)

| Feature | Status |
| --- | --- |
| Analytics (`spanstack-analytics`): events/pageviews, sessions, funnels, retention cohorts, UTM, privacy (IP anonymize/DNT/cookieless), dashboard aggregates, SQLite store | TESTED (aggregation in-memory over queried events) |
| Experiments (`spanstack-experiments`): A/B/n, deterministic bucketing, flag targeting/rollout, exposure/conversion, z-test + chi-square | TESTED vs known statistical values (tracking in-memory) |
| Error tracking (`spanstack-errors`): capture, breadcrumbs, fingerprint grouping, lifecycle/regression, alert hooks, ASGI middleware | TESTED; Sentry envelope ingest SUBSET (not a Sentry server) |
| Backup (`spanstack-backup`): SQLite + file-tree snapshots, SHA-256 manifest, retention rotation, encrypted archives, verified restore, CLI | TESTED round-trip (stdlib crypto construction, unaudited; manifest plaintext) |
| Chunked uploads (`spanstack-uploads`): resumable init/chunk/complete/abort, per-chunk + total checksums, expiry, storage protocol, JS client | TESTED incl. resume-after-restart (single-process lock) |
| Geo (`spanstack-geo`): haversine/bearing, geohash, bbox, point-in-polygon, GeoJSON, SQLite radius queries | TESTED; timezone-by-coordinates coarse SUBSET (~37 boxes, None outside) |
| Calendar (`spanstack-calendar`): events, RRULE expansion, iCalendar import/export, free-busy, reminders | TESTED; RRULE SUBSET matrix in docs/calendar.md |
| SEO (`spanstack-seo`): sitemap/index, robots.txt, meta/OG/Twitter, JSON-LD, audit checks | TESTED (audit takes caller-supplied facts) |
| Form builder (`spanstack-forms`): declarative schema, UI-kit rendering, validation, wizard, conditional fields, CSRF, submission storage/export | TESTED incl. XSS escaping |
| Admin generator (`spanstack-admin`): model-driven CRUD, search/filter/sort/paginate, bulk actions, per-resource permissions, audit, dashboard | TESTED incl. permission denial (no built-in auth — supply callback) |
| Example `examples/advanced3` (analytics + forms + admin) | TESTED |

## Advanced features batch 4 (0.18.0-alpha)

| Feature | Status |
| --- | --- |
| E-commerce (`spanstack-commerce`): products/variants/SKU, inventory reservations, cart, coupons, tax/shipping, checkout totals (Money, half-up), order lifecycle + events | TESTED exact totals (in-memory; no payments, one coupon, flat tax) |
| Booking (`spanstack-booking`): resources, weekly availability + overrides/blackouts, slots, conflict detection with buffers/capacity, cancellation policy, reminder hooks, .ics export | TESTED incl. overlap edges (in-memory; same-day windows) |
| LMS (`spanstack-lms`): courses/modules/lessons, enrollment capacity/waitlist/prerequisites, progress, quizzes (MCQ/TF/short-answer), certificates HTML/JSON | TESTED (snapshot store; no content hosting/auth) |
| Helpdesk (`spanstack-helpdesk`): tickets, per-priority SLA timers/breach, round-robin assignment, canned replies, internal vs public messages, CSAT, status workflow | TESTED (wall-clock SLA; pull-based breach) |
| Social (`spanstack-social`): follows + private-account requests, typed reactions, bookmarks, mentions parsing, fan-out-on-read feed, blocks/mutes, privacy | TESTED (in-memory; feed scans posts) |
| Chat (`spanstack-chat`): DM/group, edit/delete, read receipts/unread, typing TTL, reactions, search, realtime channel hooks | TESTED incl. real broker hook (in-memory; no E2E/attachments) |
| Revisions (`spanstack-revisions`): snapshots, field + unified text diff, restore, blame/history, retention, SQLite store | TESTED (whole-record snapshots, linear history) |
| ETL (`spanstack-etl`): CSV/JSON/NDJSON/SQLite connectors, schema mapping/coercion, transforms, quality checks + quarantine, incremental cursors, run history | TESTED (no parallelism/scheduling; JSON whole-document) |
| ML-lite (`spanstack-ml`): TF-IDF, naive Bayes, sentiment en/es/fr/de/ar/fa/ps, kNN, linear regression, item-item recommend, metrics/split | TESTED vs known values (classical ML only; dense; small lexicons) |
| Spans tools (`spanstack-spans-tools`): .spans formatter, linter ST000-ST009, Markdown doc generator | TESTED (formatter idempotent + identity on shipped examples; name-based lint) |
| Example `examples/advanced4` (commerce checkout + booking) | TESTED |

## Global release (0.19.0-alpha)

Global-first positioning and defaults (English default locale;
ps/fa supported among 14 locales, not the headline): i18n +
validation messages for 14 locales with CLDR plurals/RTL/fallback
chains, 67 world currencies + 14-locale money formatting, 141
timezone boxes / 140 zones + 70-country reference data, sentiment
lexicons es/fr/de/ar added, template/Studio language switchers
with dir=rtl handling, `@spanstack/i18n` JS SDK. See global.md.

## Ready-made templates (0.20.0-alpha)

OPTIONAL full-stack app templates, strictly opt-in (`spanstack
templates`, `spanstack new <name> --template <id>`; default `new`
unchanged): saas (workspaces/roles/mock billing), store (commerce),
booking (slots/appointments), lms (courses/quizzes/certificates),
helpdesk (tickets/SLA/CSAT), social (feed/follow/mentions). Frontend
and backend both built with Spanstack (vanilla JS + @spanstack
client/auth/i18n SDKs, no build step; auth/validation/SQLite +
domain packages), language switcher en/es/ar/fa + RTL, seeded demo
option, generated tests included, vendored standalone
(`python3 run.py`). TESTED: generated-app test suites + real-HTTP
smoke per template. Limits: mock billing, single-process,
JSON document store, bootstrap admin role — see templates.md.

## Advanced features batch 5 (0.21.0-alpha)

| Feature | Status |
| --- | --- |
| CRM (`spanstack-crm`): contacts/companies, deals pipeline stages, activities/tasks, notes, tags, explainable lead scoring, import dedupe (skip/merge) | TESTED (in-memory; per-currency totals, no conversion; rule scoring only) |
| Forum (`spanstack-forum`): categories/boards, threads/posts, moderation (pin/lock/move/soft-delete), reputation/levels, watch notifications, search + index hooks | TESTED (in-memory; substring search; no spam tooling) |
| Wiki (`spanstack-wiki`): pages, XSS-safe markdown subset, revisions + external-store hook, backlinks/broken links, TOC, ranked search, viewer/editor/admin + lock/protect | TESTED (markdown subset; linear search; last-write-wins) |
| Surveys (`spanstack-surveys`): polls/surveys, 6 question types, branching, anonymous vs hashed-token responses, aggregation/chart data, CSV/JSON export | TESTED (in-memory; no weighting/cross-tabs) |
| Kanban (`spanstack-kanban`): boards/lists/cards, fractional-index drag order + rebalance, labels/assignees/due dates, checklists, WIP limits, activity, stats | TESTED (in-memory; archive-only) |
| Reviews (`spanstack-reviews`): 1-5 ratings (half stars), verified flag, helpful votes, moderation + auto-flag, aggregates incl. Bayesian, abuse reports | TESTED (verified flag caller-asserted; literal auto-flag) |
| Media (`spanstack-media`): asset registry + checksum dedupe, folders/tags, variant plans, usage tracking/delete protection, alt-text a11y checks, storage protocol | TESTED (variant metadata only; no image processing) |
| Rules (`spanstack-rules`): condition DSL (and/or/not, comparisons, in/contains/exists/regex), actions registry, evaluation trace, priority + first/all-match conflict handling | TESTED (no eval; actions are trusted host callables) |
| Webhooks (`spanstack-webhooks`): subscriptions, HMAC-SHA256 signing, retries/backoff, DLQ + replay, delivery log, inbound verification + replay window | TESTED-MOCK (injected transport; no real network; no jitter) |
| Privacy (`spanstack-privacy`): consent categories/history, cookie consent state, export + deletion request workflows, retention policies, rights summary | TESTED (cookie unsigned; not legal advice/compliance claim) |
| Example `examples/advanced5` (CRM pipeline + kanban board) | TESTED |

## MVC architecture (0.22.0-alpha, everywhere in 0.23.0-alpha)

Spanstack apps are MVC by default (`spanstack new`; `--api` keeps
the previous style). Since 0.23 the optional templates and the
Tasks/CMS/hello-world examples use the same MVC layout with
`.spans` page shells. Docs: mvc.md.

| Feature | Status |
| --- | --- |
| Model (`spanstack_mvc.Model`): ORM + string/Field validation rules, validate-on-save, all/find_or_fail/create_validated/paginate | TESTED |
| View (`.spans` pages): `@view/@extends/@section/@yield/@include/@component/@if/@foreach/@csrf/@method`, `{{ }}` escaped, `{!! !!}` raw, helpers url/asset/csrf/old, layouts/partials/components/slots, shared data/composers, compiled cache | TESTED |
| Controller: view/json/redirect/back/abort/validate, per-action middleware, DI constructor + action injection | TESTED |
| Routes: `Route` facade, `app.mvc`/`app.mvc_resource`, `router.resource(web=True)` web CRUD (index/create/store/show/edit/update/destroy), named routes + url generation | TESTED |
| CLI: `make:model/controller/view/mvc`, MVC-default `new`, `--api` legacy | TESTED |
| Framework pages as `.spans`: shipped welcome/errors/auth/layout/nav/alert, admin panel shell, core debug error page, blog example (full MVC) | TESTED |
| Language/tools: `@view` files skipped by checker/formatter/linter, docgen notes views | TESTED |
| MVC everywhere (0.23): optional templates generate MVC apps (69 generated-app tests), Tasks/CMS/hello-world examples MVC, advanced3/4/5 + vanilla/ai-chat shells `.spans` | TESTED |

Extension audit — converted to `.spans`: framework welcome/error/
auth pages, admin shell, core debug page, blog pages, generated
project pages, template page shells, Tasks/CMS shells,
hello-world pages, advanced3/4/5 landing pages, vanilla/ai-chat
shells (per-example audit: examples/MVC-AUDIT.md). Kept with reasons: Studio `.tsx`/`index.html` and
frontend template/example entry HTML + `.jsx` (JS toolchain apps),
enterprise admin inline HTML (zero-dependency contract), visual
codegen output `.html`/`.tsx` (the output format is the point),
data reports `.html` (standalone report generation), and all
`.py`/`.css`/`.js` assets (only server-rendered framework pages
are `.spans`).

## Advanced batch 6 (0.24.0-alpha)

Ten MVC-usable domain packages (82 Python total), stdlib-only,
global-first (explicit currencies, aware datetimes, Decimal money).
Docs: advanced.md batch 6 + per-package pages.

| Feature | Status |
| --- | --- |
| Invoicing (`spanstack-invoicing`): line items/tax/discounts exact Decimal, payments allocation, credit notes, aging buckets, recurring schedules, print-ready HTML | TESTED (in-memory; HTML not PDF; no gateway/tax lookup) |
| Inventory (`spanstack-inventory`): warehouses, movements/transfers, batches/expiry FEFO, low-stock alerts, FIFO/weighted-average valuation, stocktake | TESTED (in-memory; one currency per service) |
| HR (`spanstack-hr`): departments/employees/org chart, leave accrual/requests/balances, attendance/overtime, documents checklist | TESTED (in-memory; no payroll/holiday calendar) |
| POS (`spanstack-pos`): registers/shifts/variance, sales split payments/change, refunds/restock, receipts, Z report | TESTED (card recorded only, no gateway) |
| Listings (`spanstack-listings`): listings lifecycle, text/category/price/attribute/geo-radius search, favorites, inquiries, featured/expiry | TESTED (in-memory; substring scan) |
| Careers (`spanstack-careers`): companies, job posts/search/alerts, applications pipeline/history, resume metadata validation | TESTED (metadata only; host owns uploads) |
| Events (`spanstack-events`): venues/events/ticket types, capacity holds/expiry, FIFO waitlist promotion, single-use check-in codes, revenue | TESTED (in-memory; bearer codes) |
| Donations (`spanstack-donations`): campaigns/goals, recurring pledges, exact platform fees, numbered receipts, refunds | TESTED (in-memory; no charging) |
| Memberships (`spanstack-memberships`): plans/trials, lifecycle, proration, dunning, entitlements, MRR/ARR | TESTED (in-memory; host collects charges) |
| Loyalty (`spanstack-loyalty`): points lots/FIFO expiry, tiers/multipliers, coupons from points, ledger | TESTED (in-memory; sequential coupon codes) |
| Example `examples/advanced6` (invoicing + events, MVC `.spans` page) | TESTED |
