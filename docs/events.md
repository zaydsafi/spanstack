# Events (`spanstack-events`)

Status: **TESTED** (0.24.0-alpha). Package README is the source; mirrored here.

Events domain core for Spanstack: venues, events, ticket types, orders /
reservations with capacity enforcement and hold expiry, a FIFO waitlist with
promotion on cancellation/expiry, single-use check-in codes, attendee lists
and revenue summaries. Stdlib only; no network, no persistence.

Global-first: no locale, timezone or currency defaults. Datetimes must be
timezone-aware, every event names its IANA timezone explicitly (validated
via `zoneinfo`, stored as a name string), every ticket type names its
currency explicitly (3-letter code), money is `Decimal` (floats rejected),
and revenue is grouped per currency — never summed across.

```python
from datetime import UTC, datetime, timedelta
from spanstack_events import EventManager

events = EventManager()  # clock= injectable; methods also take now=
venue = events.add_venue("Hall", city="Kabul", country="AF", capacity=100)
event = events.add_event(
    "Conf",
    venue.id,
    datetime(2026, 2, 1, 9, tzinfo=UTC),
    datetime(2026, 2, 1, 17, tzinfo=UTC),
    "Asia/Kabul",
)
events.publish_event(event.id)
ga = events.add_ticket_type(event.id, "General", "25.00", "USD", 80)

order = events.reserve(event.id, "Ada", {ga.id: 2}, buyer_email="ada@x.example")
events.confirm_order(order.id, attendee_names=["Ada", "Ben"])  # issues codes
code = events.attendees(event.id)[0].check_in_code
events.verify_check_in_code(code)  # True, does not consume
events.check_in(code)  # consumes; a second call raises
events.revenue_summary(event.id)  # {"USD": RevenueSummary(gross=50.00, ...)}
```

## Pieces

- `EventManager(clock=..., default_hold=15min)`: event lifecycle
  `draft → published → completed/cancelled`; invalid transitions raise
  `InvalidTransitionError`. Ticket capacities for one event may not exceed
  the venue capacity when the venue declares one.
- Ticket types carry price + currency, capacity and an optional sales
  window (`sales_start`/`sales_end`), enforced at reservation time.
- `reserve(...)` creates a **held** order that counts against capacity
  until confirmed, cancelled, or expired. Holds expire lazily on the next
  operation or via `expire_holds(now)`. Over-capacity raises `SoldOutError`.
  Orders may mix ticket types and currencies; `order.totals()` groups per
  currency.
- `confirm_order(...)` issues one unique check-in code per ticket (optional
  per-attendee names). `cancel_order(...)` frees capacity and promotes the
  waitlist. Cancelled orders' codes no longer verify or check in, and their
  attendees leave `attendees(event_id)`.
- Waitlist is strict FIFO per ticket type: freed capacity (cancellation or
  hold expiry) promotes the head entry into a fresh held order the buyer
  must confirm before it expires; a head entry that does not fit blocks
  later entries for that ticket type. Joining while capacity is free
  promotes immediately.
- `check_in(code)` succeeds exactly once per code; repeats raise
  `DuplicateCheckInError`, unknown codes `NotFoundError` (codes are
  case-insensitive). `remaining_capacity` / `sold_count` distinguish holds
  from confirmed sales. `revenue_summary(event_id=None)` counts confirmed
  orders only, per currency, with order/ticket counts.

## Honest limits

- In-memory, single-process domain core: no database, no multi-process
  coordination, no payments/refunds, no email/SMS delivery of codes, no UI.
  The host owns persistence, payment, identity, authorization and backups.
  Capacity enforcement is only as atomic as one process calling it.
- Check-in codes are 10 hex characters from `secrets` — unique within the
  manager and single-use, but they are bearer tokens: anyone holding a code
  can check that attendee in. No QR rendering (pair with spanstack-qr), no
  signed/offline-verifiable tickets.
- No currency conversion (pair with spanstack-money), no discounts, taxes,
  fees, seat maps or numbered seating; capacity is per ticket type only.
- Waitlist promotion ignores the sales window (entrants queued while sales
  were open) but never promotes for a non-published event.
- IDs are process-local sequences (`event-1`, ...); hosts that persist must
  map or replace them.
