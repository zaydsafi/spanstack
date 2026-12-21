# __APP_TITLE__

A ready-made support helpdesk built with the **Spanstack Framework**:
customers open and track tickets; agents work a queue with SLA badges,
public replies vs internal notes, canned replies and CSAT ratings.

## Run

```bash
SPANSTACK_SEED_DEMO=1 python3 run.py   # http://127.0.0.1:8000
```

Only Python 3.11+ is needed — the framework and JS SDKs are vendored
into `vendor/` and `sdk/` at generation time. Data persists in
`data/app.sqlite3`. Set `SPANSTACK_AUTH_SECRET` in production so
login tokens survive restarts, and drop `SPANSTACK_SEED_DEMO` there.

## Demo accounts (seed mode only)

| Email | Password | Role |
| --- | --- | --- |
| `agent@demo.local` | `demo-password-123` | agent |
| `customer@demo.local` | `demo-password-123` | customer |

Seeded with 3 tickets (one urgent and already SLA-breached, one open
with an internal note, one resolved and rated 5/5) and 2 canned replies.

## Features

- **Customers:** create tickets (subject, body, priority, category),
  track their own tickets, reply, close/reopen, rate resolved tickets
  (CSAT 1–5 + comment). Customers only ever see public messages and
  their own tickets — anything else is a 404.
- **Agents:** queue filtered by status/priority/assignee/category
  (breached first), assign to self or another agent, public replies,
  internal notes (never shown to customers), status workflow
  `new → open → pending → resolved → closed` (reopen to `open`),
  canned replies (create, preview with placeholders, insert or send),
  and stats (open, breached, unassigned, average CSAT).
- **SLA policy** (first response / resolution): urgent 15m/4h,
  high 1h/8h, normal 4h/24h, low 8h/72h. Each ticket exposes
  `sla.due_at` (resolution deadline), `sla.first_response_due_at`
  and `sla.breached`.
- In-app notifications on new tickets, replies, status changes,
  assignments and ratings (bell in the top bar). No email is sent.
- Auth (register/login/refresh), profile, 4 starter UI locales
  (en/es/ar/fa) from the shared Spanstack shell.

## How it is built

Domain logic comes from **spanstack-helpdesk**: its `Helpdesk`
service computes the status workflow, SLA due/breach state, internal
vs public message visibility, canned-reply rendering and CSAT
summaries. The service is rebuilt from the template store on each
request; tickets (including messages) and canned replies persist as
JSON documents in the shared SQLite store (`app/support/common.py`).
The browser UI is vanilla JS in `public/js/` using the `@spanstack/client`, `auth` and
`i18n` SDKs served from `/sdk/...` — no build step.

## API (all JSON, `{success, data}` envelope, Bearer auth)

| Method | Path | Who | Purpose |
| --- | --- | --- | --- |
| POST | `/api/tickets` | any | Create ticket |
| GET | `/api/tickets` | any | My tickets |
| GET | `/api/tickets/{id}` | owner/agent | Ticket + visible messages |
| POST | `/api/tickets/{id}/messages` | owner/agent | Public reply |
| POST | `/api/tickets/{id}/internal-notes` | agent | Internal note |
| POST | `/api/tickets/{id}/status` | owner/agent | Status change (customers: close/reopen) |
| POST | `/api/tickets/{id}/assign` | agent | Assign (`assignee_id`, default self) |
| POST | `/api/tickets/{id}/rate` | owner | CSAT `{score, comment}` after resolved |
| GET | `/api/agent/queue?status=&priority=&assignee_id=&category=` | agent | Work queue |
| GET | `/api/agent/stats` | agent | Counts + CSAT summary |
| GET | `/api/agents` | agent | Agent list for assignment |
| GET/POST | `/api/canned-replies` | agent | List / create canned replies |
| DELETE | `/api/canned-replies/{id}` | agent | Delete canned reply |
| POST | `/api/tickets/{id}/canned-reply/preview` | agent | Render canned reply |
| POST | `/api/tickets/{id}/canned-reply` | agent | Send canned reply |
| GET | `/api/health`, `/api/me`, `/api/notifications` | — | Shared shell |

## Tests

```bash
python3 -m pytest tests -q   # pip install pytest first
```

## Customize

- **MVC layout:** `app/models/` (Profile/Notification records),
  `app/views/` (.spans layout + home), `app/controllers/main.py`
  (routes/logic), `app/support/common.py` (shared shell),
  `public/` (css/js assets); `routes.py` builds the app and
  `run.py` serves it.
- Priorities, categories and the SLA policy: see `PRIORITIES` /
  `CATEGORIES` in `app/controllers/main.py` and `DEFAULT_SLA` in
  spanstack-helpdesk (pass a custom `sla=` map in `_load_desk`).
- UI copy and locales: `public/js/main.js` and `MESSAGES` in
  `public/js/shared.js` (starter translations; content strings are
  English — extend per locale).
- Promote a user to agent by setting their profile `role` to
  `agent` in the `profiles` collection, or seed them via
  `base.seed_user(...)`.

## Limits (honest starter scope)

- Single-process: the JSON store serializes access with a lock;
  run one instance. Swap the store for ORM models to scale out.
- **Bootstrap role:** the very first registered profile becomes an
  agent so a fresh install is usable; everyone after is a customer.
  Seed demo accounts first, or register yourself first, in production.
- Notifications are in-app only — no email/SMS sending is wired up.
- No attachments, ticket merging, or customer organizations.
