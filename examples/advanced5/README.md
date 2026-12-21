# Advanced example 5 (0.21.0-alpha)

CRM deal pipeline + kanban board in one app.

Run: `spanstack dev --app examples/advanced5/main.py:app`

- `GET /` — summary page (`.spans` view: `app/views/home.spans`)
- `GET /pipeline` — open-deal totals per stage, grouped by currency
- `POST /advance` — move the demo deal to the next pipeline stage
- `GET /board` — kanban lists/cards in drag order
- `POST /move` — drag the first To-do card into Doing

In-memory demo state; see docs/crm.md and docs/kanban.md for limits.
