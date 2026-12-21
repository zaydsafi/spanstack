# Spanstack Blog example (Milestone 3)

Controllers + validation + templates + middleware, persisted to
SQLite through the ORM (Author / Post / Comment relationships).
Migrations run and starter posts are seeded on first start; data
persists across restarts in `blog.sqlite3` (override with
`DATABASE_URL`).

## Run

```bash
uv run spanstack dev --app examples/blog/main.py:app
```

- HTML blog: http://127.0.0.1:8000/ (template pages, CSRF-protected form)
- JSON API: `GET/POST /api/posts`, `GET/PUT/PATCH/DELETE /api/posts/{id}`,
  `GET/POST /api/posts/{id}/comments`
- Routes: `uv run spanstack routes --app examples/blog/main.py:app`
- Database: `uv run spanstack database --database sqlite:///examples/blog/blog.sqlite3 --migrations examples/blog/migrations`

Creating a post with invalid data returns `422` with structured field
errors; the HTML form is protected by the CSRF middleware (the JSON API
under `/api/` is exempt). Set `SPANSTACK_SECRET_KEY` for the session cookie
secret outside local development.
