# __APP_TITLE__

A ready-made **appointment booking** app built with the Spanstack
framework: public services/resources catalog, a timezone-aware slot
picker, conflict-checked booking, cancellations with a policy, `.ics`
calendar export, and an admin schedule — all in one project with no
build step and no installs beyond Python 3.11+.

Domain logic (slot generation, availability windows, capacity/buffer
conflict detection, cancellation policy, iCalendar export) comes from
the real `spanstack-booking` package (vendored under `vendor/`, with
`spanstack-calendar` for the `.ics` rendering). The backend rebuilds a
`BookingService` from the SQLite document store on every request and
writes booking/cancellation results back, so everything persists
across restarts in `data/app.sqlite3`.

## Run it

```bash
python3 run.py                            # http://127.0.0.1:8000/
SPANSTACK_SEED_DEMO=1 python3 run.py      # with demo data + accounts
PORT=8892 python3 run.py                  # custom port (HOST works too)
```

Demo accounts (only when seeded with `SPANSTACK_SEED_DEMO=1` — local
demo only, change or delete them before any real deployment):

| Email | Password | Role |
| --- | --- | --- |
| `admin@demo.local` | `demo-password-123` | admin |
| `customer@demo.local` | `demo-password-123` | customer |

The seed creates three services (General Checkup 30 min, Consultation
60 min, Follow-up 15 min), three resources (City Clinic open every day
09:00–17:00 UTC, a weekday Consulting Office in Europe/London with a
10-minute buffer, and Studio Room B in America/New_York with capacity
2), and one upcoming sample appointment for the demo customer.

**Bootstrap rule:** the very first profile created in a fresh install
receives the `admin` role, so register first if you skip the demo
seed; everyone after that is a `customer`.

## Features

- Public catalog: services and resources with weekly availability and
  timezone; guests can browse slots before logging in.
- Slot picker: pick service + resource + date, see only free slots
  (booked/past slots and buffer/capacity rules applied server-side).
- Book, list, and cancel your own appointments; other customers'
  appointments are invisible (404).
- Cancellation policy: free until 24 hours before start; late
  cancellations are flagged and charged 50% of the service price (the
  fee is computed and stored — collecting it is your payment step).
- Download an `.ics` file for any of your appointments.
- Admin: full schedule with date/resource filters, cancel any
  appointment, create/update/deactivate services and resources
  (timezone, capacity, buffers, weekly availability).
- Auth (register/login/refresh), in-app notifications, 4 starter UI
  locales (en/es/ar/fa shell strings; template copy is English).

## API summary

Envelope: `{ "success": true, "data": ... }` /
`{ "success": false, "error": { "status", "message" } }`.
Authenticated routes take `Authorization: Bearer <access_token>`.

| Method & path | Who | What |
| --- | --- | --- |
| `GET /api/health` | public | status |
| `GET /api/services`, `GET /api/resources` | public | active catalog |
| `GET /api/resources/{id}/slots?date=YYYY-MM-DD&service_id=…` | public | free slots in the resource timezone |
| `POST /api/appointments` `{service_id, resource_id, start, notes?}` | customer | book (409 conflict, 422 outside availability/past) |
| `GET /api/appointments/mine` | customer | own appointments |
| `GET /api/appointments/{id}` | owner/admin | one appointment (404 for others) |
| `POST /api/appointments/{id}/cancel` | owner/admin | cancel with policy result |
| `GET /api/appointments/{id}/ics` | owner/admin | iCalendar download |
| `GET /api/admin/appointments?date=&resource_id=&status=` | admin | whole schedule |
| `POST /api/admin/appointments/{id}/cancel` | admin | cancel any |
| `GET/POST /api/admin/resources`, `PATCH /api/admin/resources/{id}` | admin | resource management |
| `POST /api/admin/services`, `PATCH /api/admin/services/{id}` | admin | service management |
| `GET/PATCH /api/me`, `GET /api/notifications` | signed in | profile + notifications |
| `POST /api/auth/register|login|refresh|logout` | public | auth |

Resource create/update accepts either an explicit weekly map
`{"availability": {"0": [["09:00","17:00"]], …}}` (weekday 0 = Monday)
or the simple form `{"open_time": "09:00", "close_time": "17:00",
"days": [0,1,2,3,4]}`. `start` is an ISO datetime; a naive value is
read in the resource's timezone, an offset-aware value is honoured
as-is. Appointment length always comes from the service.

## Tests

```bash
pip install pytest
python3 -m pytest tests -q
```

The suite covers health/home-view/SDK serving, the public catalog and
slots, booking + conflict + isolation + `.ics`, outside-availability
and validation errors, free and late cancellation, admin schedule and
resource management, the demo seed, and the bootstrap-admin rule.
Dates are computed relative to today (the seeded clinic is open every
day), so tests pass on any weekday.

## Customize

- **MVC layout:** `app/models/` (Profile/Notification records),
  `app/views/` (.spans layout + home), `app/controllers/main.py`
  (routes/logic), `app/support/common.py` (shared shell),
  `public/` (css/js assets); `routes.py` builds the app and
  `run.py` serves it.
- **Policy/pricing:** `POLICY` at the top of `app/controllers/main.py` (free
  window, late fee). Service prices/durations are data — edit them in
  the Admin tab or via the API.
- **Seed data:** the `seed()` function in `app/controllers/main.py`.
- **Look & copy:** `public/js/main.js` + `public/css/styles.css`; shell
  translations live in `public/js/shared.js` (`MESSAGES`).
- **Production:** set `SPANSTACK_AUTH_SECRET` (tokens and sessions
  survive restarts), `DATABASE_URL` if the SQLite file should live
  elsewhere, and `SPANSTACK_ENV=production`. See `.env.example`.

## Honest limits

- **Single-process starter.** Data lives in a JSON document store on
  SQLite (`app_kv` table); the booking service is rebuilt per request.
  Fine for one process and moderate data — move to ORM models and a
  transactional booking check before scaling out or taking payments.
- **Timezone subset.** Availability is same-day weekly windows in the
  resource's IANA timezone (no overnight windows, no per-date
  blackout UI — the domain package supports overrides if you add
  them). DST transitions follow `zoneinfo` rules for window starts.
- **No payments/reminders.** The late fee is calculated, not charged;
  `spanstack-booking` reminder hooks are not wired to email/SMS.
- **Bootstrap admin:** first registered user becomes admin (above).
- **Starter translations:** shell strings in en/es/ar/fa; booking copy
  is English until you extend `MESSAGES`.
