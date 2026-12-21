# Spanstack Blog example (MVC)

Full MVC app: models (`app/models.py`, `spanstack_mvc.Model` with
validation rules), `.spans` views (`app/views/` — layout, post pages,
partial, alert component), web + API controllers
(`app/controllers.py`), and routes (`app/routes.py`, registered through
the `Route` facade / `app.mvc_resource`). Persisted to SQLite through
the ORM (Author / Post / Comment relationships). Migrations run and
starter posts are seeded on first start; data persists across restarts
in `blog.sqlite3` (override with `DATABASE_URL`).

## Run

```bash
uv run spanstack dev --app examples/blog/main.py:app
```

- HTML blog: http://127.0.0.1:8000/ (`.spans` view pages, CSRF-protected form)
- Post page: `GET /posts/{id}`, create via `POST /posts` (303 redirect)
- JSON API: `GET/POST /api/posts`, `GET/PUT/PATCH/DELETE /api/posts/{id}`,
  `GET/POST /api/posts/{id}/comments`
- Health: `GET /health`
- Routes: `uv run spanstack routes --app examples/blog/main.py:app`
- Database: `uv run spanstack database --database sqlite:///examples/blog/blog.sqlite3 --migrations examples/blog/migrations`

Creating a post with invalid data returns `422` with structured field
errors; the HTML form is protected by the CSRF middleware (the JSON API
under `/api/` is exempt). Set `SPANSTACK_SECRET_KEY` for the session cookie
secret outside local development.
