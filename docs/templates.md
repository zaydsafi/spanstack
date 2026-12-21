# Ready-Made Templates (Optional)

Spanstack ships **optional** ready-made full-stack application
templates. They are strictly opt-in:

- `spanstack new my-app` — unchanged minimal project (the default).
- `spanstack templates` — list the ready-made catalog.
- `spanstack new my-app --template <id>` — generate a complete,
  runnable application.

Every template's **frontend and backend are both built with
Spanstack**: backend on `spanstack-core` + `spanstack-auth`
(scrypt passwords, JWT access tokens, rotating refresh tokens) +
`spanstack-database`/`spanstack-orm` (SQLite) +
`spanstack-validation` + `spanstack-http` middleware (security
headers, CORS, rate limiting) + the relevant domain package;
the page shell is a `.spans` MVC view and the client is vanilla JS using the real `@spanstack/client`,
`@spanstack/auth` and `@spanstack/i18n` SDK sources, served by the
backend — no build step, no npm install. The shell includes a
language switcher (en/es/ar/fa starter strings) with RTL switching;
the backend i18n/validation packages support 14 locales.

Generated apps are **standalone**: the framework packages they need
are vendored into `vendor/` at generation time (copied fresh from
the installed framework, so they cannot drift from the generating
version) and the JS SDKs into `sdk/`. Run anywhere with Python 3.11+:

```bash
spanstack new my-store --template store
cd my-store
SPANSTACK_SEED_DEMO=1 python3 run.py   # demo data + accounts
# open http://127.0.0.1:8000/
```

Without `SPANSTACK_SEED_DEMO=1` the app starts empty. Demo accounts
(password `demo-password-123`, local demo only) are documented in
each generated README. Template data persists in SQLite
(`data/app.sqlite3`): auth users via the ORM, template records via a
small JSON document store (`app/support/common.py`) on the same database.
Each generated app includes its own test suite:

```bash
pip install pytest
python3 -m pytest tests -q
```

## Catalog

| Id | App | Built on | Highlights |
|---|---|---|---|
| `saas` | SaaS Starter | auth, notifications, payments (mock) | Workspaces/teams with owner/admin/member roles, invites, dashboard + activity, settings, billing plans with **mock checkout** (`FakeGateway` — never charges), notifications |
| `store` | Store | commerce, money | Public catalog + search, cart, coupons, checkout with exact Money totals, inventory (no oversell), orders, admin product/order management |
| `booking` | Booking | booking, calendar | Services/resources, weekly availability, timezone-aware slot picker, conflict detection, cancellation policy, .ics export, admin schedule |
| `lms` | LMS / Courses | lms | Course catalog, modules/lessons, enrollment, progress, quizzes with server-side grading, certificates with verification codes, instructor tools |
| `helpdesk` | Helpdesk | helpdesk | Ticket submission/tracking, agent queue, public replies vs internal notes, SLA badges, canned replies, CSAT ratings |
| `social` | Social | social | Profiles, follow + private-account requests, posts feed, likes, comments, bookmarks, @mentions with notifications, blocks/mutes |

## Customizing

A generated template is your app, not a framework dependency:

Generated apps use the MVC architecture (0.23):

- `app/models/` — models (Profile/Notification records);
  `app/controllers/main.py` — template routes/logic;
  `app/views/layouts/app.spans` + `app/views/home.spans` — the page
  shell as `.spans` views rendered by `spanstack-mvc`;
  `routes.py` — entrypoint (`create_app`/`app`).
- `app/support/common.py` — shared shell (auth, store,
  profiles/roles, notifications, MVC/static mounting).
- `public/js/main.js` — client views; `public/js/shared.js` —
  auth/i18n shell; `public/css/styles.css` — Spanstack brand UI
  (RTL-safe). Asset URLs are unchanged (`/styles.css`, `/main.js`,
  `/shared.js`, `/sdk/...`).
- `vendor/` — vendored framework; regenerate the template with a
  newer framework to refresh it, or replace with installed packages
  (`uv add spanstack-...` / pip) and delete `vendor/`.
- Grow beyond the JSON document store by adding ORM models
  (`spanstack-orm`) — see [database.md](database.md).

## Honest limits

Templates are **TESTED** starters (each generated app's tests plus
real-HTTP smoke runs), still alpha like the framework:

- Single-process dev server (`run.py`); production needs a real ASGI
  server, `SPANSTACK_AUTH_SECRET`, and a reviewed deployment — see
  [deployment.md](deployment.md).
- SaaS billing is a **mock** (`spanstack-payments` FakeGateway): no
  real charges, no live Stripe verification.
- Bootstrap rule: the first profile in a fresh install receives the
  admin/owner/agent/instructor role so the app is usable without seed
  data; seeded demo admins keep their role. Change roles in the
  database before any real use, and never seed demo accounts in
  production.
- Template records use a JSON document store on SQLite (simple,
  persistent, single-process); it is not a substitute for modeled
  tables at scale.
- Notifications are in-app only (no email/SMS sending).
- Frontend shell strings are starter translations (en/es/ar/fa);
  template content copy is English starter text to replace.
- No file uploads, payments, or third-party integrations beyond the
  mock checkout; domain-package limits in
  [known-limitations.md](known-limitations.md) apply.
