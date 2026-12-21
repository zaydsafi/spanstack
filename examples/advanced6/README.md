# Advanced example 6 — invoicing + events (MVC)

Batch 6 showcase: `spanstack-invoicing` (exact Decimal totals, partial
payment) and `spanstack-events` (ticket capacity, check-in codes), with
the summary page as an MVC `.spans` view.

Run: `spanstack dev --app examples/advanced6/main.py:app`, then GET `/`,
`/invoice`, `/event`; POST `/pay`, `/check-in`.
