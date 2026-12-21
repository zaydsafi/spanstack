# __APP_TITLE__

A ready-made multi-workspace **SaaS starter** built entirely with the
Spanstack framework: register/login, workspaces (teams) with
owner/admin/member roles, email invites, a dashboard with stats and
an activity feed, workspace settings, mock billing and in-app
notifications. No build step, no npm install — the framework and the
`@spanstack/client|auth|i18n` SDKs are vendored next to the app.

## Run

```bash
SPANSTACK_SEED_DEMO=1 python3 run.py   # with demo accounts + workspace
python3 run.py                         # clean install
```

Then open http://127.0.0.1:8000/ (`HOST`/`PORT` env vars override).
Requires Python 3.11+; nothing to install.

### Demo accounts (seed mode only)

| Email | Password | Role |
| --- | --- | --- |
| `owner@demo.local` | `demo-password-123` | owner of "Demo Workspace" |
| `member@demo.local` | `demo-password-123` | member of "Demo Workspace" |

## Features

- **Auth** — register/login/refresh/logout (spanstack-auth, scrypt
  hashing, JWT), profile editing, notifications bell.
- **Workspaces** — create/list/open/delete; creator is the owner.
  Non-members cannot see a workspace at all (404).
- **Members & invites** — invite by email: existing users are added
  immediately (with a notification); unknown emails get a pending
  invite that is accepted automatically on register/login via
  `POST /api/invites/accept-check`. Role changes (admin/member),
  member removal and leaving are owner/admin-gated (members get 403).
- **Dashboard** — member count vs. plan seat limit, plan/status,
  activity count, pending invites, recent activity feed.
- **Billing (mock)** — Free/Pro/Team plans; checkout runs through
  spanstack-payments' `FakeGateway` (checkout session + subscription)
  and persists the resulting subscription state. **No card is
  collected and nothing is ever charged.** Seat limits are enforced
  on invites.
- **Settings** — workspace name/description (owner/admin), your
  display name/bio.
- **i18n shell** — language switcher (en/es/ar/fa starter strings)
  with RTL support.

## API summary

All responses use the `{success, data}` envelope; send
`Authorization: Bearer <access_token>` for authenticated routes.

| Method & path | Who | What |
| --- | --- | --- |
| `GET /api/health` | public | health + template id |
| `POST /api/auth/register` · `/login` · `/refresh` · `/logout` | public/auth | auth |
| `GET/PATCH /api/me` | auth | profile |
| `GET /api/notifications` · `POST /api/notifications/{id}/read` · `/read-all` | auth | notifications |
| `GET/POST /api/workspaces` | auth | list mine / create |
| `GET/PATCH/DELETE /api/workspaces/{id}` | member / owner+admin / owner | workspace |
| `GET /api/workspaces/{id}/dashboard` · `/activity` | member | stats + feed |
| `GET /api/workspaces/{id}/members` | member | members (+ pending invites for managers) |
| `POST /api/workspaces/{id}/invites` | owner/admin | invite by email |
| `DELETE /api/workspaces/{id}/invites/{invite_id}` | owner/admin | revoke invite |
| `POST /api/invites/accept-check` | auth | accept pending invites for my email |
| `PATCH/DELETE /api/workspaces/{id}/members/{user_id}` | owner/admin | role change / remove |
| `POST /api/workspaces/{id}/leave` | member | leave workspace |
| `GET /api/billing/plans` | auth | plan catalog (mock) |
| `GET /api/workspaces/{id}/billing` | member | current subscription |
| `POST /api/workspaces/{id}/billing/checkout` | owner/admin | mock checkout → activate plan |
| `POST /api/workspaces/{id}/billing/cancel` | owner/admin | cancel → back to Free |

## Tests

```bash
pip install pytest
python3 -m pytest tests -q
```

The suite covers health/home-view/SDK serving, auth, workspace CRUD,
invites (existing + pending), isolation, role denial, mock billing
and the seeded demo data.

## Customize

- **MVC layout:** `app/models/` (Profile/Notification records),
  `app/views/` (.spans layout + home), `app/controllers/main.py`
  (routes/logic), `app/support/common.py` (shared shell),
  `public/` (css/js assets); `routes.py` builds the app and
  `run.py` serves it.
- `app/controllers/main.py` — your routes and logic (plans live in `PLANS` at
  the top). `app/support/common.py` is the shared shell: auth, profiles,
  notifications and the SQLite JSON document store.
- `public/js/main.js` — the views; `public/js/shared.js` +
  `public/css/styles.css` are the shell (nav, auth form, toasts,
  language switcher). Escape user data with `esc()` from shared.js.
- `vendor/` — vendored Spanstack packages, copied at generation time.
  Treat as read-only; regenerate the app (or copy newer package
  sources in) to upgrade the framework. `sdk/` holds the JS SDKs.
- Configuration via environment: see `.env.example`
  (`DATABASE_URL`, `SPANSTACK_AUTH_SECRET`, `SPANSTACK_ENV`,
  `SPANSTACK_SEED_DEMO`). Set a real `SPANSTACK_AUTH_SECRET` in
  production so tokens survive restarts.
- **Real billing:** replace the `FakeGateway` calls in
  `billing_checkout`/`billing_cancel` with a real gateway adapter
  (spanstack-payments ships a Stripe-shaped adapter over a mock
  transport to model the integration) and drive plan changes from
  verified webhooks.

## Limits (read before shipping)

- **Mock billing only** — checkout/subscription state is simulated
  locally; no payment provider is contacted.
- **Demo-grade bootstrap:** the first profile created in a fresh
  install automatically receives the `owner` account role so the app
  is usable without seed data. Register your own account first, or
  seed demo data and remove it before going live.
- **Single process:** data lives in one SQLite file (auth tables +
  JSON document store). Fine for a starter/small deployment; move to
  ORM models + a server database when you outgrow it.
- Starter translations cover the shell only; template content strings
  are English — extend `MESSAGES` in `public/js/shared.js`.
