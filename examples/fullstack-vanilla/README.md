# Spanstack fullstack-vanilla example

Zero-install end-to-end: one Python backend serves the API, the vanilla
frontend, **and** the JS SDK sources (under `/sdk`), so the browser imports
the real `@spanstack/client` + `@spanstack/auth` code with no npm install and no
build step.

## Run

From the repository root:

```bash
uv run spanstack dev --app examples/fullstack-vanilla/backend/app.py:app
```

Open http://127.0.0.1:8000/ — register, log in, manage notes, try the
WebSocket echo and the SSE ticker.

Optional environment:

| Variable | Default |
| --- | --- |
| `DATABASE_URL` | `sqlite:///.../backend/vanilla.sqlite3` |
| `SPANSTACK_AUTH_SECRET` | ephemeral development secret (tokens die on restart) |
| `SPANSTACK_ENV` | `development` |

## What's inside

- `backend/app.py` — `Application` + `mount_auth` (auth contract:
  `/api/auth/*`), protected `GET /api/profile`, notes CRUD
  (`/api/notes`, in-memory per user), WebSocket echo (`/ws`), SSE
  (`/api/events`), `/sdk/*` static mount of `packages/spanstack-frontend/js`,
  app shell rendered from `frontend/index.spans` (`.spans` view) with
  SPA fallback, static assets served as files. The auth and frontend
  integration points are single, clearly marked sections.
- `frontend/` — `index.spans` (app-shell view) + `main.js` + `styles.css`, Spanstack brand
  (Midnight Navy `#101426`, Indigo `#6366F1`, Violet `#8B5CF6`, Cyan
  `#06B6D4`, Connected-S inline SVG). Imports:
  `import { createClient } from '/sdk/client/src/index.js'`.
- `tests/test_vanilla_backend.py` — contract tests via `TestClient`
  (register/login/refresh/me, protected notes CRUD + ownership, 422s,
  `/sdk` serving, SPA fallback). Run with the repo test suite or
  `uv run pytest examples/fullstack-vanilla/tests -q`.
