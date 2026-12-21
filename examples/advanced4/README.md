# Advanced example 4 (0.18.0-alpha)

E-commerce checkout + resource booking in one app.

Run: `spanstack dev --app examples/advanced4/main.py:app`

- `GET /` — summary page (`.spans` view: `app/views/home.spans`)
- `POST /checkout` — 2 shirts with SAVE10 coupon, exact Money totals, order paid
- `GET /slots` — bookable 1-hour slots for room-1 (Asia/Kabul, 15-min buffer)
- `POST /book` — book the first available slot

In-memory demo state; see docs/commerce.md and docs/booking.md for limits.
