# Spanstack Tasks — full-stack CRUD app built with Spanstack

A complete task-manager web app built **using the Spanstack framework
itself**: authentication, a protected CRUD API, validation, an ORM on a
persistent SQLite database, and a professional dark-brand UI (a
`.spans` MVC view plus `public/` assets) — all served by one Spanstack
app, with **no build step**.

## Run it (one command)

From the Spanstack repository root:

```bash
uv run spanstack dev --app examples/spanstack-crud-app/routes.py:app
```

Then open **http://127.0.0.1:8000/** — register an account and start
adding tasks. Works in a phone browser too (responsive layout).

Equivalent: `uv run python examples/spanstack-crud-app/run.py`
(`HOST`/`PORT` env vars override the bind address).

### Standalone zip

`spanstack-crud-app.zip` is self-contained: the framework packages it
needs are vendored under `vendor/` and the JS SDK under `sdk/`, so it
runs without the repo:

```bash
unzip spanstack-crud-app.zip
cd spanstack-crud-app
python3 run.py            # Python 3.11+, standard library only
```

Then open http://127.0.0.1:8000/.

### Demo account (optional)

Start with `SPANSTACK_SEED_DEMO=1` to seed a local-demo user with sample
tasks:

- Email: `demo@spanstack.local`
- Password: `demo-password-123` (local demo only — stored hashed)

Otherwise just register your own account in the UI.

### Environment

| Variable | Default |
| --- | --- |
| `DATABASE_URL` | SQLite file `tasks.sqlite3` in the example root (persists across restarts) |
| `SPANSTACK_AUTH_SECRET` | Ephemeral dev secret with a warning — set it so login tokens survive restarts |
| `SPANSTACK_ENV` | `development` |
| `SPANSTACK_SEED_DEMO` | unset; `1` seeds the demo user above |

## What it does

- **Auth** — register, login, logout, refresh-token rotation (with reuse
  protection), session restore across reload, route guard (logged-out
  visitors see the login view). Passwords are hashed with scrypt;
  access tokens are JWTs (`spanstack-auth`).
- **Tasks CRUD** — create, list, view, edit (PUT), partial update
  (PATCH), delete, toggle complete. Fields: title, description, status
  (`todo` / `in_progress` / `done`), priority (`low` / `medium` /
  `high`), due date, created/updated timestamps.
- **Owner isolation** — every query is scoped to the logged-in user;
  another user's task returns 404 for read/edit/delete/toggle.
- **Search / filter / sort / pagination** — literal text search over
  title + description (LIKE wildcards escaped, always parameterized),
  status/priority filters, six sort orders, page/per_page pagination.
- **Validation** — `spanstack-validation` schemas server-side; 422
  responses carry per-field messages shown inline in the UI.
- **Security** — security headers + CORS middleware, global rate limit
  plus auth login rate limiting, bearer-token API (no auth cookies, so
  no CSRF surface), no passwords/tokens in responses or logs.

## API

All responses use the Spanstack envelope `{success, data}` /
`{success: false, error: {status, message}, errors?}`.

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| POST | `/api/auth/register` | – | `{name, email, password}` → 201 tokens + user |
| POST | `/api/auth/login` | – | `{email, password}` → tokens + user |
| POST | `/api/auth/refresh` | – | `{refresh_token}` → rotated tokens |
| POST | `/api/auth/logout` | Bearer | Revoke refresh token |
| GET | `/api/auth/me` | Bearer | Current user |
| GET | `/api/health` | – | Health check |
| GET | `/api/tasks` | Bearer | List own tasks: `search`, `status`, `priority`, `sort`, `page`, `per_page` |
| POST | `/api/tasks` | Bearer | Create task → 201 |
| GET | `/api/tasks/{id}` | Bearer | One own task (404 if not yours) |
| PUT | `/api/tasks/{id}` | Bearer | Replace task |
| PATCH | `/api/tasks/{id}` | Bearer | Partial update |
| POST | `/api/tasks/{id}/toggle` | Bearer | Toggle done ⇄ todo |
| DELETE | `/api/tasks/{id}` | Bearer | Delete task |

## Architecture — which Spanstack package does what

| Piece | Package |
| --- | --- |
| App, routing, middleware stack | `spanstack-core`, `spanstack-routing`, `spanstack-http` |
| Register/login/refresh/logout, scrypt, JWT, guards | `spanstack-auth` (`mount_auth`) |
| `Task` model (`app/models/task.py`), owner-scoped queries, pagination | `spanstack-orm` |
| SQLite connection, schema creation | `spanstack-database` |
| Task payload + filter validation | `spanstack-validation` |
| Page shell (`.spans` view, SPA fallback) | `spanstack-mvc` (`ViewEngine`, `app/views/`) |
| CSS/JS assets | `public/css/styles.css`, `public/js/main.js` served at `/styles.css`, `/main.js` |
| Browser API client, auth state, forms | `@spanstack/client`, `@spanstack/auth` (served from `/sdk`, no npm/build) |
| Dev server | `spanstack-cli` (`spanstack dev`) |

The browser side is vanilla JS on purpose: it imports the real SDK ES
modules from `/sdk`, so the whole app runs with one command and zero
install — the most reliable way to try it from a phone or a fresh zip.
A React/Vue/Next/Nuxt frontend could consume the same API via the
`@spanstack/*` SDKs.

## Structure (MVC)

```
app/
  models/task.py          Task ORM model (+ status/priority constants)
  controllers/main.py     create_app(): auth, tasks API, shell/assets/SDK
  views/layouts/app.spans Page layout (head, header, script)
  views/home.spans        Tasks page shell rendered at /
public/css/styles.css     served at /styles.css
public/js/main.js         served at /main.js
routes.py                 entry point: create_app + app (spanstack dev)
run.py                    one-command runner
tests/                    pytest suite
```

`create_app(public_dir=...)` overrides the `public/` assets directory
(`frontend_dir=` is kept as a deprecated alias for it), and
`views_dir=` overrides `app/views/`.

## Tests

```bash
uv run pytest examples/spanstack-crud-app/tests -q
```

Covers the auth flow (register/login/refresh rotation + reuse
rejection/logout), unauthenticated rejection, full CRUD lifecycle,
owner isolation, validation 422s, search/filter/sort/pagination
(including literal `%`/`_` search and an injection attempt), and data
persistence across an app restart on the same database file.

## Notes / honest limits

- This is an example app, not a production deployment: the dev server
  is for local use; production should use a real ASGI server, HTTPS,
  a set `SPANSTACK_AUTH_SECRET`, and a managed database.
- Building this app exposed one framework gap, fixed in the framework:
  `where_like(..., escape=...)` / `or_where_like(...)` were added to
  `spanstack-orm` and `spanstack-database` so user search text can be
  matched literally (with tests in both packages).
