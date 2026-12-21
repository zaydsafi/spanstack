# Examples MVC / `.spans` audit

Audit of the examples for conversion to MVC (`spanstack_mvc`
Model/Controller) with `.spans` views, done for Spanstack
0.22.0-alpha. Scope: every example **except** `blog`,
`spanstack-crud-app` and `spanstack-cms` (converted separately;
`blog` is already full MVC). No package, docs or version files were
changed.

## Decision rule

Convert a page to a `.spans` view only when the example itself owns
and serves that page. Do **not** convert:

- JSON APIs, CLI/scripts, or language programs (no page to render);
- pages rendered by the package being demonstrated (admin panel,
  form builder, UI-kit showcase, GraphQL playground) — replacing
  them would hide the thing the example exists to show;
- frontend-framework entries (Vite needs `frontend/index.html`;
  `.jsx`/`.vue` keep their extensions);
- generated output (`visual-site/generated*`, data-analytics
  reports) — it is hash-marked and regeneration refuses manual
  edits; a `.spans` target would be a codegen feature in the
  generating package, not an example edit.

## Results

| Example | Type | MVC status | Reason / change |
| --- | --- | --- | --- |
| `hello-world` | Page + JSON API | **Full MVC (converted)** | `User` dataclass model (`app/models/__init__.py`), `HomeController`/`UserController` (`spanstack_mvc.Controller`, `app/controllers/main.py`), `.spans` views (`app/views/layouts/app.spans`, `home.spans`, `user.spans`), `routes.py`, `main.py` entrypoint still exports `app`. See the `/` decision below. |
| `advanced` | JSON API | Not MVC | GraphQL + search + i18n + notes + health probes. The only HTML is the package-mounted GraphQL playground (`/graphql/playground`). Nothing example-owned to render. |
| `advanced2` | JSON/WS API + 1 page | Not MVC | `/ui` serves `spanstack_ui.showcase_page()` — the UI kit's own showcase is the demo. Rest is notify/inbox JSON + realtime WS. |
| `advanced3` | Pages + JSON API | **Partial (converted)** | Landing page `GET /` was an inline HTML string; now `app/views/home.spans` rendered via `ViewEngine` (pageview tracking kept). `/signup` (spanstack-forms) and `/admin` (spanstack-admin) stay package-rendered — they are the demos. Handlers remain function routes, not controllers. |
| `advanced4` | Page + JSON API | **Partial (converted)** | Summary `GET /` inline HTML → `app/views/home.spans`. Checkout/slots/book stay JSON function routes over commerce/booking package objects. |
| `advanced5` | Page + JSON API | **Partial (converted)** | Summary `GET /` inline HTML → `app/views/home.spans`. Pipeline/board stay JSON function routes over CRM/kanban package objects. |
| `ai-chat` | SPA shell + JSON/SSE API | **Partial (converted)** | Backend served `frontend/index.html` statically; shell is now `frontend/index.spans` (`@view`, server-rendered `{{ title }}`) rendered by `ViewEngine` with the same SPA fallback. `main.js`/`styles.css`/`/sdk/*` unchanged; `.spans` source is never served raw (404). API handlers remain function routes. |
| `data-analytics` | CLI/scripts + generated files | Not MVC | Deterministic dataset → workbook/charts/`report.html`/`report.pdf`. The HTML is a generated report artifact, not a served page. |
| `enterprise-saas` | JSON API + package admin | Not MVC | Tenants/SSO/MFA/audit are JSON; the only HTML is the spanstack-admin panel mounted at `/admin`, which is part of the demo. |
| `fullstack-react` | API + React/Vite frontend | Not MVC | Backend is API-only; `frontend/index.html` is the Vite entry and `src/*.jsx` are React. Keep framework extensions. |
| `fullstack-vanilla` | SPA shell + JSON/WS/SSE API | **Partial (converted)** | Backend served `frontend/index.html`; shell is now `frontend/index.spans` rendered by `ViewEngine` with the same SPA fallback (replaces `mount_frontend`, which serves a static `index.html`). Static assets, `/sdk/*`, auth/notes API unchanged; `.spans` source 404s. API handlers remain function routes. |
| `fullstack-vue` | API + Vue/Vite frontend | Not MVC | Backend is API-only; `frontend/index.html` is the Vite entry and `src/*.vue` are Vue SFCs. Keep framework extensions. |
| `language` | `.spans` language programs + JSON web demo | Already `.spans` (not views) | The `.spans` files are Spanstack-language programs (no `@view`); `web/app.spans` is a language-written JSON controller. Converting them to views would destroy the language demo. |
| `marketplace-demo` | CLI script | Not MVC | Publishes/searches/installs a plugin against a local registry and prints proof. No server, no pages. |
| `plugins` | Plugin samples | Not MVC | `hello-world` (startup greeting + CLI command), `audit-logger` (model-event hooks), `custom-visual-component` (component/panel descriptors). No pages served. |
| `visual-site` | Generated site | Not MVC | `project.json` is the source; `generated/`, `generated-react/`, `generated-vue/` are hash-marked generated output. Hand-converting would be overwritten/refused on regeneration; a `.spans` target belongs in `spanstack-visual` codegen. |

## `hello-world`: why `/` stays JSON

`tests/test_example.py` (repo root; `pyproject.toml` puts
`examples/hello-world` on the pytest `pythonpath`, so it imports
`main:app` directly) pins the original shapes exactly:

- `GET /` → `{"message": "Welcome to Spanstack"}`
- `GET /users/42` → `{"user_id": 42}`
- `GET /hello/world?lang=en` → `{"hello": "world", "query": {"lang": "en"}}`

So `/` was **not** turned into the HTML home. All three JSON
endpoints are preserved byte-for-byte (now served by controllers
reading through the `User` model), and the HTML pages were added
alongside: `GET /home` (home view, lists the model's sample users)
and `GET /users/{id}/page` (user view). `examples/hello-world/main.py`
keeps the same eviction guard as `examples/blog/main.py` so the
top-level `app` package / `routes` module resolve to this example
even when another example's `app` package was imported first in the
same test process.

## Behaviour notes for the shell conversions

`ai-chat` and `fullstack-vanilla` previously used
`spanstack_frontend.mount_frontend` (static `index.html`, SPA
fallback, JSON 404 for `/api/*` misses). The replacement keeps those
semantics: `/` and extensionless unknown paths render the shell
(`cache-control: no-cache`, as before), `/api/*` misses and
extensioned misses are JSON 404s, `/styles.css` and `/main.js` are
served as files (now `no-cache` via the examples' existing
`_serve_file`, where `mount_frontend` sent `max-age=3600`), and
`/index.spans` returns 404 instead of leaking view source.
`mount_frontend` itself remains a supported, tested
`spanstack-frontend` API documented in `docs/frontend.md`; these two
examples simply no longer need it once the shell is a view.

## Verification

- `tests/test_example.py` + new
  `examples/hello-world/test_hello_world_example.py` (JSON shapes
  unchanged; `/home` and `/users/{id}/page` render model data),
  also run together with `tests/test_blog_example.py` to prove the
  `app`-package collision guard works in both orders.
- `examples/advanced3`, `advanced4`, `advanced5` example tests.
- `examples/fullstack-vanilla/tests`, `examples/ai-chat/tests`,
  plus manual probes of `/`, `/index.spans` (404), `/styles.css`,
  `/main.js`, SPA fallback, `/api/nope` (JSON 404) on both.
- `spanstack routes --app examples/hello-world/main.py:app` lists
  `/`, `/hello/{name}`, `/users/{id}`, `/home`, `/users/{id}/page`.
