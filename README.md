<p align="center">
  <img src="assets/spanstack-logo.svg" alt="Spanstack Connected S logo" width="120" height="120">
</p>

<h1 align="center">Spanstack Framework</h1>

<p align="center"><strong>Build Anything. Connect Everything.</strong></p>

<p align="center">
  Universal Full-Stack Development Framework &amp; Ecosystem<br>
  Built for developers everywhere — worldwide languages, currencies,
  timezones, RTL + LTR. See [docs/global.md](docs/global.md).<br>
  Version 0.25.0-alpha · MVC architecture (Models, .spans Views, Controllers) — alpha, not production-ready
</p>

---

Spanstack is a universal full-stack development platform designed to connect
programming languages, backend systems, frontend technologies, databases,
AI, development tools and infrastructure into one extensible ecosystem:
**One Ecosystem. Unlimited Possibilities.**

## Status

**0.25.0-alpha — alpha software, not production-ready, not published.**
All 12 milestones plus advanced batches, MVC architecture, global
(i18n/RTL) support, and optional ready-made templates are implemented
at alpha quality (82 Python packages). Alpha minor releases may break
APIs. The Spanstack name, domains, and package namespaces have **not**
been trademark-checked or legally cleared, and the MIT licence is a
placeholder choice. Honest, evidence-based status:
[docs/feature-status.md](docs/feature-status.md) ·
[docs/known-limitations.md](docs/known-limitations.md) ·
[docs/compatibility.md](docs/compatibility.md) ·
[docs/support-policy.md](docs/support-policy.md) ·
[docs/api-stability.md](docs/api-stability.md)

## Install

**Spanstack is not on PyPI yet** — `pip install spanstack` does not
install this framework today. Install **from source** (Python 3.11+,
3.13 tested; [uv](https://docs.astral.sh/uv/); Rust/Node optional):

```bash
git clone <repository-url> spanstack
cd spanstack
uv sync
uv run spanstack --version
uv run spanstack doctor
```

A future `pip install spanstack` / `uv add spanstack` is planned only
after the launch gates in
[docs/release-checklist.md](docs/release-checklist.md) (trademark,
domain, namespace reservation, hosting, licence, security contact).

## Quickstart

```bash
uv run spanstack new myapp          # MVC project by default (--api = API-only)
cd myapp
uv run spanstack dev --app app.main:app
# open http://127.0.0.1:8000/
uv run spanstack test
```

Full tutorial (model / controller / `.spans` view / route, run and
test): [docs/quickstart.md](docs/quickstart.md). Optional ready-made
full-stack templates: `uv run spanstack templates` — see
[docs/templates.md](docs/templates.md).

## Architecture

MVC by default (Models, `.spans` Views, Controllers), Python
orchestration with optional Rust acceleration (identical Python
fallbacks), stdlib-first with zero runtime dependencies, ASGI core,
global-first i18n/money/timezones/RTL. Overview:
[docs/architecture.md](docs/architecture.md) · MVC:
[docs/mvc.md](docs/mvc.md) · Decisions:
[docs/architecture/decisions/](docs/architecture/decisions/README.md)
(ADR 0001–0006).

## Documentation and community

- Docs: [quickstart](docs/quickstart.md) ·
  [getting started](docs/getting-started.md) ·
  [feature status](docs/feature-status.md) ·
  [roadmap](docs/roadmap.md) · [FAQ](docs/faq.md)
- Support: [SUPPORT.md](SUPPORT.md) ·
  [support policy](docs/support-policy.md)
- Security: [SECURITY.md](SECURITY.md) (report vulnerabilities privately)
- Contributing: [CONTRIBUTING.md](CONTRIBUTING.md) ·
  [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) ·
  [GOVERNANCE.md](GOVERNANCE.md)
- Licence: [LICENSE](LICENSE) (MIT, placeholder choice)

---

## Detailed feature tour

The sections below keep the full milestone-by-milestone detail.

> **Status:** Milestone 12 (Production Ecosystem, final milestone) on Milestone 11 (Enterprise), Milestone 10
> Advanced Runtime, the Milestone 9
> Data Ecosystem, the Milestone 8
> Visual Development, the Milestone 7
> Studio foundation, the Milestone 6
> AI ecosystem, the Milestone 5
> full-stack ecosystem, the Milestone 4
> Spanstack Language, Milestone 3 database ecosystem, Milestone 2 backend
> framework and Phase 1 foundation. This repository currently contains a
> working Python + Rust backend framework, the original Spanstack
> programming language (`.spans`: lexer, parser, AST, semantic + gradual
> type checking, interpreter, Python interoperability, Python code
> generation), authentication (scrypt passwords, JWT + rotating refresh
> tokens, API tokens, RBAC), websockets/SSE, OpenAPI 3.1 + typed
> TypeScript client generation, a frontend adapter architecture with
> zero-dependency JavaScript SDKs (`@spanstack/client`, `@spanstack/auth`,
> `@spanstack/react`, `@spanstack/vue`, `@spanstack/next`, `@spanstack/nuxt`,
> `@spanstack/ai` — the
> npm scope is **not** verified or published; use `file:` paths), a
> Tailwind/Bootstrap styling manager, frontend/fullstack generators and
> a unified dev server — application lifecycle, ASGI
> HTTP handling, routing with groups/controllers/resources, a middleware
> suite (CORS, sessions, CSRF, rate limiting, gzip, security headers),
> schema validation with messages in 14 locales, an autoescaping
> template engine, dependency injection, a database layer (connections,
> query builder, schema builder, migrations, seeders/factories) and an
> ORM (models, relationships, eager loading, soft deletes, events),
> CLI, project generator, an optional Rust native extension with Python
> fallbacks, tests, documentation and CI configuration. SQLite is fully
> tested; PostgreSQL was **live-tested 2026-12-21** (real 16.2,
> local socket), MySQL dialect SQL-tested, live-unverified.
> React/Next.js/Vue/Nuxt templates were npm-installed, typechecked,
> built and smoke-served 2026-12-21 (Frontend CI green 2026-12-21 (run 50798652370, all 5 legs)); other
> frameworks in the brief are PLANNED registry entries — see the
> compatibility matrix in [docs/frontend.md](docs/frontend.md), and an
> AI ecosystem (`spanstack-ai`: provider adapters for OpenAI/Anthropic/
> Gemini/Mistral/Groq/Cohere/Ollama/LM Studio/llama.cpp/Hugging Face +
> a deterministic local offline provider, unified client with streaming/
> structured output/retries/fallbacks/budgets, embeddings + vector
> stores, RAG with citations, agents/tools/MCP-shaped export, CLI
> `spanstack ai ...`, `spanstack.ai` language stdlib, `@spanstack/ai` JS SDK,
> `examples/ai-chat`). **Live AI provider APIs are NOT verified** — no
> real keys were available; adapters are mock-tested against documented
> wire shapes, and the local provider is an offline stand-in, not a
> real model (see [docs/ai.md](docs/ai.md)), and Spanstack Studio
> (`spanstack studio`: runnable web-mode IDE — explorer, editor with
> diagnostics/completion, PTY terminal, logs, git panel, `.spans`
> debugger — plus `spanstack lsp`, and a Tauri 2 + React/Monaco desktop
> shell in `apps/studio/` whose frontend tsc+vite build is verified
> but which is **DESKTOP-BUILD-NOT-VERIFIED**: no binary exists yet), and
> Visual Development (`spanstack-visual`: schemaVersion 1 document model,
> component library + block templates, themes/tokens, custom
> components, data binding, and code generation to HTML/React/Next/
> Vue/Nuxt/Angular/Svelte with Tailwind/Bootstrap variants and
> manual-edit preservation; Studio `/api/visual/*` API and
> `spanstack visual` CLI). The generated HTML site is **TESTED-RUNNABLE**;
> framework targets are **COMPILE-CHECKED** (all six built +
> strict-typechecked 2026-12-21; browser runtime unverified), and
> the Data Ecosystem (`spanstack-data`: spreadsheet
> engine with formulas/validation/conditional formatting, CSV/TSV/
> JSON + XLSX/ODS **subset** formats, analytics tables with a safe
> query DSL, SVG charts + Chart.js/ECharts config adapters, HTML/PDF/
> XLSX/CSV reports; Studio Data view + `/api/data/*`, `spanstack data`
> CLI, `spanstack.data` language stdlib, `@spanstack/data` JS SDK,
> `examples/data-analytics`). Workbooks/tables are in-memory;
> Plotly/Matplotlib adapters are **PLANNED**.
> All 12 milestones are now implemented at **alpha** quality:
> plugin system, local/private package registry + Studio marketplace,
> deployment generators (STRUCTURAL; docker build NOT-RUN), docs site
> generator, compatibility matrix, release tooling with SBOM, and a
> final ecosystem audit. A hosted public registry/marketplace is
> **PLANNED**. See [docs/feature-status.md](docs/feature-status.md),
> [docs/known-limitations.md](docs/known-limitations.md) and
> [docs/release-checklist.md](docs/release-checklist.md). **Not
> production-ready, not published.**
>
> The Spanstack name, domains and package namespaces have **not** been
> trademark-checked or legally cleared (brief §0.8).

## Quickstart (detailed)

Requirements: Python 3.13 (3.11+ supported), [uv](https://docs.astral.sh/uv/).
Rust (stable) is optional — it builds the native accelerator; everything
works without it via Python fallbacks.

```bash
uv sync                 # create the workspace venv and install packages
uv run spanstack --version
uv run spanstack doctor
uv run spanstack dev --app examples/blog/main.py:app
# visit http://127.0.0.1:8000/ (blog) and http://127.0.0.1:8000/api/posts
# or the minimal demo: uv run spanstack dev --app examples/hello-world/main.py:app
```

Create a new project:

```bash
uv run spanstack new myproject
cd myproject
spanstack dev --app app.main:app
spanstack routes --app app.main:app
spanstack test
```

## Hello, Spanstack

```python
from spanstack_core import Application

app = Application("myproject")


@app.get("/")
async def home():
    return {"message": "Welcome to Spanstack"}


@app.get("/users/{id}")
async def show_user(id: int):
    return {"user_id": id}
```

The application is a standard ASGI app: it runs under the bundled
`spanstack dev` server (stdlib-based, for local development), under any ASGI
server, and in-process through `spanstack_http.TestClient`.

Milestone 2 adds controllers, validation and templates:

```python
from spanstack_core import Application
from spanstack_routing import ApiController
from spanstack_validation import Schema, String, validate_request

app = Application("blog", templates={"home.html": "<h1>{{ title }}</h1>"})
post_schema = Schema({"title": String(required=True, min_length=3)})


class PostController(ApiController):
    async def index(self):
        return self.paginate([{"id": 1, "title": "Welcome"}])

    async def store(self):
        data = await validate_request(self.request, post_schema)
        return self.created(data)  # invalid input -> 422 with field errors


app.resource("/api/posts", PostController)  # index/store/show/update/destroy


@app.get("/")
async def home():
    return app.render_template("home.html", {"title": "Welcome to Spanstack"})
```

See `examples/blog` for the full working version with middleware
(CORS, sessions, CSRF, security headers, request logging).

Milestone 3 adds the database layer and ORM (SQLite fully tested;
PostgreSQL live-tested 2026-12-21, MySQL SQL-tested/live-unverified):

```python
from spanstack_database import Database
from spanstack_orm import BelongsTo, HasMany, IntegerField, Model, StringField, TextField

Model.set_database(Database("sqlite:///app.sqlite3"))


class Author(Model):
    fillable = ["name"]
    id = IntegerField(primary_key=True, auto_increment=True)
    name = StringField(max_length=120)
    posts = HasMany("Post", foreign_key="author_id")


class Post(Model):
    fillable = ["title", "body", "author_id"]
    id = IntegerField(primary_key=True, auto_increment=True)
    title = StringField(max_length=120)
    body = TextField()
    author_id = IntegerField(nullable=True)
    author = BelongsTo(Author, foreign_key="author_id")


author = Author.create(name="Salahuddin")
author.posts.create(title="Hello", body="First post")
posts = Post.query().with_("author").order_by("id", "desc").get()  # eager, no N+1
```

```bash
spanstack make:migration create_posts_table
spanstack migrate && spanstack seed && spanstack database
```

Full guide: [docs/database.md](docs/database.md). The blog example now
persists to SQLite through the ORM.

Milestone 4 adds the Spanstack language (`.spans` files):

```spanstack
module app

from spanstack.http import Response

class UserController {
    async function index() -> Response {
        users = await User.all()
        return Response.json({"success": true, "data": users})
    }

    async function show(id: Int) -> Response {
        user = await User.find(id)
        if user == null {
            return Response.notFound()
        }
        return Response.json(user)
    }
}
```

```bash
spanstack run examples/language/hello.spans
spanstack check examples/language/fibonacci.spans   # --json for tooling
spanstack compile examples/language/hello.spans -o hello.py
spanstack repl
spanstack dev --app examples/language/web/main.py:app   # the controller above, live
```

Gradual static typing, classes/interfaces/traits/structs/enums,
closures, pattern matching, async/await, Python interoperability both
ways (`import python:math`; `load_module` from Python). Full guide:
[docs/language.md](docs/language.md); specification with the honest
implemented-vs-PLANNED table:
[specifications/language/SPEC.md](specifications/language/SPEC.md).
No native/JIT backend and no performance claims.

Milestone 5 adds the full-stack ecosystem: authentication, JavaScript
SDKs, frontend adapters, styling manager, generators and a unified
dev server.

```bash
spanstack create fullstack myapp --frontend react --styling tailwind
cd myapp && spanstack dev            # backend + frontend, /api proxied
spanstack create frontend web --framework vue --styling bootstrap
spanstack styling add tailwind       # or: styling list / check / remove
spanstack frontend detect            # adopt an existing frontend project
spanstack openapi --app app.main:app -o openapi.json
spanstack generate:client --app app.main:app -o client.ts
spanstack dev --app examples/fullstack-vanilla/backend/app.py:app  # zero-install demo
```

```js
import { createClient } from "@spanstack/client";   // file: path until published
import { createAuth } from "@spanstack/auth";
const client = createClient({ baseUrl: "http://127.0.0.1:8000" });
const auth = createAuth(client);
await auth.login({ email, password });           // tokens stored, auto-refresh
const me = await client.get("/api/auth/me");     // envelope unwrapped
```

Full guide + honest compatibility matrix: [docs/frontend.md](docs/frontend.md).

Milestone 6 adds the AI ecosystem. It runs offline by default with a
deterministic local provider (an extractive/echo stand-in, **not a real
model**); real providers are configured by environment variables only
(`SPANSTACK_AI_PROVIDER=openai` + `OPENAI_API_KEY=...`) and their live APIs
are **not verified** in this milestone (mock-tested adapters).

```python
from spanstack_ai import AIClient, InMemoryVectorStore, RagPipeline

client = AIClient.from_env()  # local demo unless configured
print(client.chat("Hello").text)
for chunk in client.stream("Tell me more"):
    print(chunk.delta, end="")

rag = RagPipeline(client, InMemoryVectorStore(), namespace="docs")
rag.ingest_texts(["The slogan of Spanstack is Build Anything. Connect Everything."])
answer = rag.answer("What is the slogan of Spanstack?")
print(answer.text, answer.citations)  # grounded, with [n] citations
```

```bash
spanstack ai providers                # capabilities + key presence (values hidden)
spanstack ai chat "hello" --stream
spanstack ai rag ingest docs/ && spanstack ai rag ask "What is Spanstack?"
spanstack ai agent run "what is 2*(3+4)?"
spanstack dev --app examples/ai-chat/backend/app.py:app   # chat/RAG/agent UI
```

```js
import { createAIClient } from "@spanstack/ai";   // file: path until published
const ai = createAIClient({ baseUrl: "http://127.0.0.1:8000" });
await ai.chat("Hello");
await ai.ragAsk("What is Spanstack?");            // { text, sources, citations }
```

Full guide + provider matrix: [docs/ai.md](docs/ai.md).

Milestone 7 adds Spanstack Studio. Web mode runs today; the Tauri
desktop shell is source awaiting a desktop build:

```bash
uv run spanstack studio --workspace examples/blog
# open the printed http://127.0.0.1:8765/?token=... URL
uv run spanstack lsp        # language server for any LSP editor
```

Full guide + security model: [docs/studio.md](docs/studio.md).

Milestone 8 adds Visual Development: design pages as documents,
generate real code:

```bash
uv run spanstack visual new "My Site" --template landing
uv run spanstack visual generate my-site --target html --out site
uv run spanstack visual serve my-site        # http://127.0.0.1:8080/
uv run spanstack visual generate my-site --target react --styling tailwind --out site-react
```

Full guide + codegen matrix: [docs/visual-builder.md](docs/visual-builder.md).

Milestone 9 adds the Data Ecosystem: spreadsheets, analytics, charts
and reports, dependency-free:

```python
from spanstack_data import Workbook, read_csv
import io

table = read_csv(io.StringIO("region,revenue\nNorth,100\nSouth,200\n"))
print(table.group_by(["region"], {"revenue": "sum"}).to_records())
print(table.query("where revenue > 150 | sort revenue desc").to_records())

workbook = Workbook()
sheet = workbook.add_sheet("Sales")
sheet.set("B2", 100)
sheet.set("B3", 200)
sheet.set("B4", "=SUM(B2:B3)")
workbook.recalculate()
assert sheet.value("B4") == 300
```

```bash
uv run spanstack data describe examples/data-analytics/sales.csv
uv run spanstack data pivot examples/data-analytics/sales.csv \
  --index region --columns product --values revenue
uv run spanstack data report examples/data-analytics/sales.csv \
  --title Sales --format pdf --out /tmp/sales.pdf
uv run spanstack studio   # Data view: import, edit grid, analytics, charts, reports
```

XLSX/ODS are a tested **subset** (sheets/formulas/styles/merges, not
full Excel fidelity); tables are in-memory. Full guide + format
matrix: [docs/data.md](docs/data.md).

Milestone 10 adds the Advanced Runtime: queues, cache, workers,
monitoring, memory tooling, a language optimizer and benchmarks:

```python
from spanstack_queues import Queue, SQLiteBackend
from spanstack_cache import Cache

queue = Queue(SQLiteBackend("jobs.sqlite3"))


@queue.handler("send.email")
def send_email(payload): ...


queue.dispatch("send.email", {"to": "ada@example.com"})
cache = Cache()
cache.set("user:1", {"name": "Ada"}, ttl=300)
```

```bash
uv run spanstack queue work --db jobs.sqlite3 --once
uv run spanstack start --workers 4 --app app.main:app --port 8000
uv run spanstack workers status
uv run spanstack bench --quick        # benchmark suites (full: spanstack bench)
uv run spanstack doctor               # now checks 19 packages
```

Benchmark results are measured on one machine and reported with
methodology and losses included — see
[benchmarks/RESULTS.md](benchmarks/RESULTS.md) and
[docs/benchmarks.md](docs/benchmarks.md). Full runtime guide:
[docs/runtime.md](docs/runtime.md).

Milestone 11 adds Enterprise: multi-tenancy with isolation tests,
SSO/MFA, RBAC/ABAC, a tamper-evident audit log, the Part 15 admin
panel, monitoring/alerting and scaling support:

```python
from spanstack_enterprise import TenantStore, TenantMiddleware, AdminSite

tenants = TenantStore("tenants.sqlite3")
tenants.create("acme", "Acme Inc")
app.add_middleware(TenantMiddleware, store=tenants, strategies=("header",))
site = AdminSite(audit=audit_log)
site.mount(app, prefix="/admin", auth_checker=check_admin)
```

```bash
uv run spanstack tenant create acme --name "Acme Inc"
uv run spanstack audit verify
uv run spanstack keys create ci --scope notes.read
uv run spanstack sso            # honest SSO matrix (mock-tested / subset / planned)
uv run spanstack doctor         # now checks 51 packages
```

External identity providers are **mock-tested, never live-verified**;
SAML is a documented subset; LDAP is PLANNED; passkeys are a SUBSET (0.16). Full guide:
[docs/enterprise.md](docs/enterprise.md).

## What's in Milestone 12 (all 12 milestones)

| Package | Responsibility |
| --- | --- |
| `packages/spanstack-core` | Application, lifecycle, config/env + profiles, DI (constructor injection, lifetimes), service providers, request context, debug pages, maintenance mode |
| `packages/spanstack-http` | ASGI Request/Response, streaming/file/XML, uploads, ETag/304, negotiation, middleware suite (CORS, sessions, CSRF, rate limit, gzip, security headers, logging), test client |
| `packages/spanstack-routing` | Decorator routing, typed/optional params, groups, constraints, subdomains, controllers + resource routes, pagination, binders, named routes + URL generation, 404/405 |
| `packages/spanstack-validation` | Schema validation (nested/list/custom/async), structured errors, JSON-Schema export, 14-locale messages |
| `packages/spanstack-templates` | Autoescaping template engine: filters, loops, includes, inheritance, loaders + cache |
| `packages/spanstack-runtime` | Native utilities (20 functions) + Python fallbacks, async concurrency, metrics/Prometheus/health/trace-id, process pool + worker supervisor, memory tooling |
| `packages/spanstack-queues` | Job queues: memory/SQLite backends, priority/delay/retries/DLQ/cron, worker, CLI (Redis/RabbitMQ PLANNED) |
| `packages/spanstack-cache` | Cache: memory LRU+TTL/file/SQLite/null backends, tags, stampede protection, stale-while-revalidate, HTTP cache middleware (Redis/Memcached PLANNED) |
| `packages/spanstack-enterprise` | Enterprise: multi-tenancy + isolation, OIDC/SAML-subset/SCIM/MFA/sessions, RBAC/ABAC, API keys, field encryption, audit hash chain + GDPR helpers, admin panel, SLO/alerts/tracing, scaling + k8s templates (external IdPs mock-tested; LDAP PLANNED; passkeys SUBSET) |
| `packages/spanstack-plugins` | Plugin system: manifest, discovery, lifecycle + rollback, hooks with priority/error isolation, permission contract (not a sandbox), settings, generator |
| `packages/spanstack-registry` | Local/private package registry (publish/yank/search/download/stats, immutability, checksum+HMAC signing, API keys), client install with semver resolution + lockfile, marketplace model (hosted public registry PLANNED) |
| `packages/spanstack-graphql` | GraphQL schema/execution/introspection/playground (no subscriptions/interfaces) |
| `packages/spanstack-oauth` | OAuth2 social login code+PKCE, Google/GitHub presets (TESTED-MOCK) |
| `packages/spanstack-mail` | SMTP/array/log mailers, mailables, queue hook, auth emails (TESTED-MOCK) |
| `packages/spanstack-storage` | Local/S3-compatible storage, signed URLs, upload validation |
| `packages/spanstack-search` | SQLite FTS5 search + LIKE fallback, model indexing hooks |
| `packages/spanstack-i18n` | Catalogs, negotiation, CLDR plurals, 14-locale formatting, RTL |
| `packages/spanstack-image` | Image detect/dimensions/EXIF-strip/PNG-subset resize (SUBSET) |
| `packages/spanstack-api` | API versioning, idempotency, request-id/JSON log, health probes |
| `packages/spanstack-testing` | FakerLite, factories, snapshots, DB refresh/rollback |
| `packages/spanstack-realtime` | Public/private/presence channels over WS+SSE, presence roster, `@spanstack/realtime` JS client |
| `packages/spanstack-notifications` | Database/mail/SMS/push/broadcast notifications, inbox, preferences |
| `packages/spanstack-payments` | Checkout/subscriptions/invoices/refunds, Stripe adapter + signed webhooks (TESTED-MOCK) |
| `packages/spanstack-passkeys` | WebAuthn passkeys SUBSET: ceremonies, ES256/RS256, clone detection |
| `packages/spanstack-qr` | Pure-Python QR encoder V1-10, SVG/PNG/terminal (no decode) |
| `packages/spanstack-money` | Decimal money, 67 world currencies, allocation, 14-locale formatting, FX interface |
| `packages/spanstack-workflow` | State machines: guards/hooks/audit/SQLite, Mermaid/DOT diagrams |
| `packages/spanstack-importexport` | Streaming CSV/JSON/NDJSON import/export, validation reports |
| `packages/spanstack-pwa` | Manifest/service-worker generators, offline fallback, VAPID push helpers |
| `packages/spanstack-ui` | Accessible server-rendered UI components, brand CSS dark/light, showcase |
| `packages/spanstack-analytics` | Event analytics: sessions, funnels, retention, UTM, privacy modes |
| `packages/spanstack-experiments` | A/B/n experiments, flag targeting, significance tests |
| `packages/spanstack-errors` | Error tracking: grouping, lifecycle, Sentry-envelope subset |
| `packages/spanstack-backup` | Backup/restore: checksums, encryption, retention, CLI |
| `packages/spanstack-uploads` | Resumable chunked uploads + JS client |
| `packages/spanstack-geo` | Geo: geohash, distance, GeoJSON, radius queries |
| `packages/spanstack-calendar` | Calendar: RRULE subset, iCalendar, free-busy |
| `packages/spanstack-seo` | SEO: sitemap, robots, meta/JSON-LD, audit |
| `packages/spanstack-forms` | Declarative form builder, wizard, CSRF, submissions |
| `packages/spanstack-admin` | Model-driven CRUD admin with permissions/audit |
| `packages/spanstack-commerce` | E-commerce: catalog/variants, inventory reservations, cart, coupons, tax/shipping, orders |
| `packages/spanstack-booking` | Booking: resources, availability, slots, conflict detection, cancellation policy |
| `packages/spanstack-lms` | LMS: courses/lessons, enrollment, progress, quizzes, certificates |
| `packages/spanstack-helpdesk` | Helpdesk: tickets, SLA timers, assignment, canned replies, CSAT |
| `packages/spanstack-social` | Social: follows, reactions, bookmarks, mentions, feed, blocks/privacy |
| `packages/spanstack-chat` | Chat: DM/group, read receipts, typing, reactions, search, realtime hooks |
| `packages/spanstack-revisions` | Revisions: snapshots, field/text diff, restore, blame, retention |
| `packages/spanstack-etl` | ETL pipelines: connectors, mapping, quality checks, cursors, run history |
| `packages/spanstack-ml` | ML-lite: TF-IDF, naive Bayes, sentiment en/es/fr/de/ar/fa/ps, kNN, regression, recommend |
| `packages/spanstack-spans-tools` | .spans formatter (idempotent), linter, doc generator |
| `packages/spanstack-crm` | CRM: contacts/companies, deals pipeline, activities, lead scoring, import dedupe |
| `packages/spanstack-forum` | Forum: categories/boards, threads/posts, moderation, reputation, watch/search hooks |
| `packages/spanstack-wiki` | Wiki: pages, XSS-safe markdown, revisions, backlinks, TOC, search, permissions |
| `packages/spanstack-surveys` | Polls/surveys: question types, branching, anonymous/token responses, results/export |
| `packages/spanstack-kanban` | Kanban: boards/lists/cards, fractional ordering, labels, checklists, WIP limits |
| `packages/spanstack-reviews` | Reviews: ratings, verified flag, helpful votes, moderation, aggregates, abuse reports |
| `packages/spanstack-media` | Media library: asset registry, folders/tags, variant plans, usage, alt-text checks |
| `packages/spanstack-rules` | Rules engine: condition DSL, actions registry, trace, priority/conflict handling |
| `packages/spanstack-webhooks` | Webhooks: subscriptions, HMAC signing, retries/backoff/DLQ, inbound verification |
| `packages/spanstack-privacy` | Privacy center: consent, cookie state, export/deletion workflows, retention |
| `packages/spanstack-invoicing` | Invoicing: invoices/line items/tax, payments allocation, credit notes, aging, recurring, print-ready HTML |
| `packages/spanstack-inventory` | Inventory: warehouses, stock movements/transfers, batches/expiry FEFO, low-stock alerts, FIFO/average valuation |
| `packages/spanstack-hr` | HR: employees/departments/org chart, leave balances/requests/accrual, attendance/overtime, documents checklist |
| `packages/spanstack-pos` | POS: registers/shifts, sales split payments/change, refunds, receipts, daily Z report |
| `packages/spanstack-listings` | Listings: marketplace/real-estate listings, filters/geo radius, favorites, inquiries, featured/expiry |
| `packages/spanstack-careers` | Careers: companies, job posts/search/alerts, applications pipeline, resume metadata validation |
| `packages/spanstack-events` | Events: venues, ticket types/capacity/holds, waitlist promotion, single-use check-in codes, revenue |
| `packages/spanstack-donations` | Donations: campaigns/goals, recurring pledges, platform fees, numbered receipts, refunds |
| `packages/spanstack-memberships` | Memberships: plans/trials, subscription lifecycle, proration, dunning, entitlements, MRR |
| `packages/spanstack-loyalty` | Loyalty: points earn/redeem lots/expiry, tiers, coupons from points, ledger |
| `packages/spanstack-mvc` | MVC: Model (ORM + validation rules), `.spans` View engine (layouts/sections/partials/components/helpers), Controller, Route facade + web resource routes — see [docs/mvc.md](docs/mvc.md) |
| `benchmarks/` | Benchmark harness + 12 suites + measured RESULTS.md (external frameworks NOT RUN) |
| `packages/spanstack-database` | Connections/pooling, read/write routing, dialects (SQLite + PostgreSQL live-tested; MySQL SQL-tested, live unverified), parameterized query builder, schema builder, transactions/savepoints, migrations, seeders/factories |
| `packages/spanstack-orm` | Models/fields/casting, mass-assignment guard, relationships (belongs/has/many-to-many/polymorphic), eager loading, soft deletes, events, optimistic locking, UUID/ULID keys |
| `packages/spanstack-language` | Spanstack language: lexer/parser/AST, semantic + gradual type checking, interpreter, stdlib modules, Python interop, Python codegen, diagnostics |
| `packages/spanstack-auth` | Authentication: scrypt passwords, JWT HS256, rotating refresh tokens, API tokens + abilities, RBAC roles/permissions, email verification + password reset, mountable `/api/auth` routes, guards |
| `packages/spanstack-frontend` | Frontend adapter registry + compatibility matrix, static/SPA serving, dev proxy, Tailwind/Bootstrap styling manager, `spanstack.toml` frontend config; `js/` holds the zero-dependency `@spanstack/*` JavaScript SDKs (incl. `@spanstack/ai`, `@spanstack/data`) |
| `packages/spanstack-ai` | AI ecosystem: provider adapters (mock-tested, live NOT verified) + deterministic local provider, client (streaming/structured/retries/fallbacks/budgets/audit), prompting, embeddings/vector stores, RAG with citations, agents/tools/MCP-shaped export, security helpers |
| `packages/spanstack-studio` | Studio backend + runnable web-mode IDE: workspace/files (confined), editor services (diagnostics/symbols/completion/hover/definition/format), search/replace+undo, PTY terminal, tasks, logs, git service, `.spans` debugger, token-auth local server |
| `packages/spanstack-visual` | Visual Development: document model (schema/patch/undo/history), component library + blocks, themes/tokens, custom components, data binding, code generation (html/react/next/vue/nuxt/angular/svelte, css/tailwind/bootstrap, manual-edit preservation), workspace service |
| `packages/spanstack-data` | Data Ecosystem: spreadsheet engine (formulas, validation, conditional formatting), CSV/TSV/JSON + XLSX/ODS subset formats, analytics tables + query DSL, SVG charts + Chart.js/ECharts config, HTML/PDF/XLSX/CSV reports |
| `packages/spanstack-lsp` | Language server (stdio JSON-RPC): diagnostics, completion, hover, definition, symbols, formatting for `.spans`/Python/JSON/TOML |
| `apps/studio` | Tauri 2 + React/TypeScript/Tailwind/Monaco desktop shell source — **DESKTOP-BUILD-NOT-VERIFIED**, no binary yet (see docs/studio.md) |
| `packages/spanstack-cli` | `spanstack --version / new / dev / routes / doctor / test / migrate… / seed / database / run / check / compile / repl / create frontend / create fullstack / frontend detect·adopt·matrix / styling list·add·remove·check / openapi / generate:client / ai providers·models·chat·embed·rag·agent·usage / studio / lsp / visual new·list·generate·export·import·serve / data import·export·describe·query·pivot·chart·report·sheet / queue work·stats·failed·retry·flush / start --workers / workers status / bench / tenant / audit / admin / sso / keys / package / plugin / make:plugin / registry / deploy / backup / docs / upgrade / release / audit-repo` |
| `native/crates/spanstack-native` | PyO3 extension (maturin): the runtime utilities in Rust |
| `native/crates/spanstack-serialization` | Minimal JSON value encoder/parser |
| `native/crates/spanstack-watcher` | Directory snapshots and diffs |
| `native/crates/spanstack-compression` | Run-length compression |
| `examples/hello-world` | Minimal runnable demo |
| `examples/blog` | Full MVC blog: models, web + API controllers, `.spans` views, SQLite ORM, validation + CSRF, migrations/seeder |
| `examples/language` | `.spans` examples (hello, fibonacci, classes, collections, async/interop, errors) + web controller served by the framework |
| `examples/fullstack-vanilla` | Zero-install full-stack demo: auth + protected notes API + websocket echo + SSE + brand UI, served by the backend |
| `examples/spanstack-crud-app` | **Spanstack Tasks**: complete full-stack CRUD app on Spanstack itself — register/login/refresh auth, owner-isolated tasks (search/filter/sort/pagination), validation, ORM on persistent SQLite, brand UI, no build step |
| `examples/spanstack-cms` | **Spanstack CMS**: large full-stack CMS on Spanstack itself — public site + blog (search/filter/pagination, RSS, sitemap, SEO), admin panel, admin/editor/author/subscriber roles, posts/pages/categories/tags, media library, comment moderation, menus, settings, activity log, XSS-safe Markdown, no build step |
| `examples/fullstack-react` / `examples/fullstack-vue` | React/Vue frontends using the SDKs against the auth API (template level; `npm install` to run) |
| `examples/visual-site` | Visual project (landing + login + dashboard, custom component, form + data binding) with committed generated HTML/React/Vue output |
| `examples/data-analytics` | Deterministic sales dataset, formula workbook, analytics/charts/reports with committed outputs |
| `examples/enterprise-saas` | Two isolated tenants, mock SSO, MFA, API keys, audit verify, admin panel over HTTP |
| `examples/marketplace-demo` | Publish sample plugin to local registry, search, install (checksum+signature), enable, hooks fire |
| `examples/plugins` | Sample plugins: hello-world, audit-logger, custom visual component |
| `examples/advanced` / `advanced2` / `advanced3` / `advanced4` / `advanced5` / `advanced6` | Advanced-feature showcases: GraphQL+search+i18n; realtime+notifications+UI kit; analytics+forms+admin; commerce+booking; CRM+kanban; invoicing+events |
| Ready-made templates (optional) | `spanstack templates` lists 6 opt-in full-stack apps (saas/store/booking/lms/helpdesk/social); `spanstack new my-app --template store` generates a complete frontend+backend built with Spanstack, standalone via `python3 run.py` — see [docs/templates.md](docs/templates.md). Default `spanstack new` creates an MVC project (`--api` keeps the previous style) |
| `examples/ai-chat` | AI demo: chat/stream/RAG/agent/usage endpoints + brand UI importing `@spanstack/ai` from `/sdk`; sample docs ingested at startup; local demo provider by default |

Runtime dependencies: **none** — Spanstack is standard-library-first.
Dev tools: pytest, pytest-asyncio, pytest-cov, Ruff, Mypy, Maturin.

## Build the native extension (optional)

```bash
uv run maturin develop --release --manifest-path native/crates/spanstack-native/Cargo.toml
uv run spanstack doctor   # native (Rust) should now report the version
```

Force the Python fallback any time with `SPANSTACK_DISABLE_NATIVE=1`.

## Tests and quality

```bash
uv run pytest -v
node --test packages/spanstack-frontend/js/tests/*.test.js
uv run ruff check .
uv run ruff format --check .
uv run mypy packages
cargo test
cargo fmt --check
cargo clippy --all-targets
```

CI lives in `.github/workflows/`: Python and Rust workflows are green
on the private GitHub repo; the Frontend workflow (matrix
react/vue/next/nuxt/sdk via `scripts/ci-frontend.sh` — generate,
npm install, typecheck, build; SDK leg runs the node suite with render
tests un-skipped) was added 2026-12-21; first run green (50798652370, all 5 legs).

## Brand

- **Logo:** Connected S — geometric span-bridge symbol
  ([assets/spanstack-logo.svg](assets/spanstack-logo.svg), monochrome variant in
  [assets/spanstack-logo-mono.svg](assets/spanstack-logo-mono.svg))
- **Visual identity:** Dark Futuristic — Midnight Navy `#101426`, Spanstack
  Indigo `#6366F1`, Electric Violet `#8B5CF6`, Neon Cyan `#06B6D4`,
  Cloud White `#F8FAFC`, Slate `#64748B`
- **Typography:** Space Grotesk (logo/headings), Inter (UI/body),
  JetBrains Mono (code)
- **Slogan:** Build Anything. Connect Everything.

Full brand and architecture notes: [docs/brand.md](docs/brand.md),
[docs/architecture.md](docs/architecture.md).

## Roadmap

All 12 milestones are built at alpha quality. What remains is the path
to 1.0: trademark/domain/namespace clearance, proving CI, live-service
verification, desktop build, hosted registry — see
[docs/roadmap.md](docs/roadmap.md) and
[docs/release-checklist.md](docs/release-checklist.md). Feature status
is tracked honestly in [docs/feature-status.md](docs/feature-status.md).

## License

MIT (placeholder choice; the project owner can change it before
any public release). See [LICENSE](LICENSE).
