# Advanced example 3 (0.17.0-alpha)

Analytics + form builder + model-driven admin in one app.

Run: `spanstack dev --app examples/advanced3/main.py:app`

- `GET /` — tracked landing page (`.spans` view: `app/views/home.spans`)
- `GET /stats` — analytics dashboard aggregates
- `GET|POST /signup` — declarative form with validation + submission storage
- `GET /admin` — admin dashboard; `/admin/posts` CRUD list

Note: the demo admin has no auth (dev convenience); supply a permission
callback / auth middleware in real apps — see docs/admin.md.
