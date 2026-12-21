# Spanstack fullstack-react example

React frontend (React 18.3.1 + Vite 5.4 (`@vitejs/plugin-react`)) talking to a Spanstack backend through the
`@spanstack/client`, `@spanstack/auth` and `@spanstack/react` SDKs, referenced via
`file:` paths into `packages/spanstack-frontend/js/` (the `@spanstack` npm scope
is not verified/published yet).

> **TEMPLATE-ONLY in CI:** this example is not built or run in CI (no npm
> installs there). The SDK cores behind it are node-tested; treat the
> frontend as a checked-in template you run locally.

## Run

Terminal 1 — backend (from the repository root):

```bash
uv run spanstack dev --app examples/fullstack-react/backend/app.py:app
```

Terminal 2 — frontend:

```bash
cd examples/fullstack-react/frontend
npm install
npm run dev
```

Open http://localhost:5173 — register, log in, manage notes. Vite proxies
`/api` (and `/ws`) to the backend on `http://localhost:8000`, so no CORS
setup is needed in development; the backend also allows the Vite origin
directly. Copy `.env.example` to `.env` to point at a different API URL
(`VITE_SPANSTACK_API_URL`).

## What's inside

- `backend/app.py` — API only: `mount_auth` (`/api/auth/*`), protected
  `GET /api/profile`, notes CRUD (`/api/notes`, in-memory per user), CORS
  for the Vite dev origin. The auth integration point is one marked
  section. Environment: `DATABASE_URL`, `SPANSTACK_AUTH_SECRET`, `SPANSTACK_ENV`.
- `frontend/` — Vite app, Spanstack brand CSS (Midnight Navy `#101426`,
  Indigo `#6366F1`, Violet `#8B5CF6`, Cyan `#06B6D4`, Connected-S logo).
  `src/main.jsx` wires `createClient` + `createAuth` into `<AuthProvider>`;
`src/App.jsx` uses `useAuth`, `useQuery(['notes'], …)` and `useMutation`
with cache invalidation.
