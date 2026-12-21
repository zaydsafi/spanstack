# Spanstack CMS

A large full-stack content management system built with the **Spanstack
Framework itself** — public website, blog, admin panel, roles, media
library, comments, menus, settings, RSS/sitemap and a REST API. No build
step, no third-party Python dependencies (stdlib + Spanstack packages).

## Run it

From the Spanstack repo root:

```bash
SPANSTACK_SEED_DEMO=1 uv run python examples/spanstack-cms/run.py
# or: uv run spanstack dev --app examples/spanstack-cms/backend/app.py:app
```

From the standalone zip (framework vendored under `vendor/`):

```bash
unzip spanstack-cms.zip && cd spanstack-cms
SPANSTACK_SEED_DEMO=1 python3 run.py
```

Then open:

- Public site: <http://127.0.0.1:8000/>
- Admin panel: <http://127.0.0.1:8000/admin>

`HOST`/`PORT` env vars override the bind address. Set
`SPANSTACK_AUTH_SECRET` so login tokens survive restarts, and
`DATABASE_URL` / `CMS_MEDIA_DIR` to relocate the SQLite file / uploads.

### Accounts

- With `SPANSTACK_SEED_DEMO=1`: demo admin
  `admin@spanstack.local` / `admin-password-123` (local demo only,
  stored scrypt-hashed) plus sample posts, pages, categories, tags, menus.
- Without seeding: **the first registered user becomes admin**; later
  registrations are subscribers until an admin promotes them
  (Admin → Users). Registration can be switched off in Settings.

## Features

**Public site** (server-rendered with `spanstack-templates`, autoescaped)

- Home with featured + latest posts; blog with search, category/tag/author
  filtering and pagination; post pages with rendered Markdown, author,
  date, reading time, related posts and approved comments
- Static pages (`/page/<slug>`), category/tag/author archives
- RSS (`/rss.xml`), sitemap (`/sitemap.xml`), `robots.txt`, SEO meta +
  Open Graph tags, styled 404
- Comment submission with validation, moderation queue and rate limiting

**Admin panel** (vanilla JS + real `@spanstack/client` / `@spanstack/auth`
SDKs, dark Spanstack brand, phone-friendly)

- Dashboard: counts, 14-day post chart, recent posts/activity
- Posts: draft/published/scheduled/archived, auto unique slugs, excerpt,
  featured image, category, tags, SEO fields, Markdown editor with live
  preview, publish/unpublish; authors manage only their own posts
- Pages, categories, tags CRUD
- Media library: upload (type/size/magic-byte validation, server-generated
  filenames), list, copy URL, delete, use as featured image
- Comments moderation: approve/reject/spam/delete
- Users: role changes (admin/editor/author/subscriber), deactivate/activate
- Site settings: title, tagline, posts per page, comments on/off,
  registration on/off — persisted and applied immediately
- Menus editor (header/footer links), activity log

**Content engine** (`backend/content.py`)

- XSS-safe Markdown subset: raw HTML is always escaped, link/image URLs
  are allowlisted (`http(s)://`, `mailto:`, relative)
- Slugify with uniqueness, auto excerpts, reading time
- Scheduled posts go public when `publish_at` arrives (query-time);
  drafts/archived/future posts are never public

**Security**

- `spanstack-auth`: scrypt password hashing, JWT access tokens, rotating
  refresh tokens with reuse rejection, login rate limiting
- Server-side role checks on every admin API (subscriber → 403,
  unauthenticated → 401); author ownership isolation
- Parameterized SQL everywhere (ORM), literal LIKE search escaping
- Security headers, CORS, global + comment rate limits, upload
  extension/content/traversal defenses, SVG sandbox CSP when serving

## API (summary)

| Area | Endpoints |
|---|---|
| Auth | `POST /api/auth/register|login|refresh|logout`, `GET /api/auth/me` |
| Public | `GET /api/site`, `GET /api/posts?search&category&tag&author&page&per_page`, `GET /api/posts/{slug}`, `POST /api/posts/{slug}/comments`, `GET /api/pages/{slug}`, `GET /api/categories`, `GET /api/tags` |
| Admin | `GET /api/admin/dashboard`, CRUD `/api/admin/posts|pages|categories|tags|media|menus`, `POST /api/admin/posts/{id}/publish|unpublish`, `POST /api/admin/preview`, `GET /api/admin/comments`, `POST /api/admin/comments/{id}/approve|reject|spam`, `GET /api/admin/users`, `PUT /api/admin/users/{id}/role`, `POST /api/admin/users/{id}/activate|deactivate`, `GET|PUT /api/admin/settings`, `GET /api/admin/activity` |

Responses use the Spanstack envelope `{success, data}` /
`{success: false, error, errors}`; validation failures are 422 with
per-field errors.

## Architecture — Spanstack packages used

| Package | Role |
|---|---|
| `spanstack-core` | Application, routing, middleware |
| `spanstack-auth` | Register/login/refresh/logout, RBAC roles |
| `spanstack-orm` + `spanstack-database` | Models, queries, SQLite persistence |
| `spanstack-validation` | Request schemas, 422 field errors |
| `spanstack-templates` | Server-rendered public site (autoescape) |
| `spanstack-http` | Request/response, CORS, security headers, rate limiting, multipart uploads |
| `@spanstack/client`, `@spanstack/auth` | Admin panel SDKs (served at `/sdk`) |
| `spanstack-cli` | Dev server (`run.py` / `spanstack dev`) |

Layout: `backend/app.py` (routes), `backend/models.py`,
`backend/content.py` (Markdown/slug engine), `frontend/` (admin panel),
`tests/test_cms_app.py`.

## Tests

```bash
uv run pytest examples/spanstack-cms/tests -q
```

Covers the roles matrix, post lifecycle visibility (draft/scheduled/
archived), slug uniqueness, Markdown XSS, comments + moderation, media
upload validation, settings application (comments/registration toggles),
menus, activity log, RSS/sitemap, search/pagination, restart persistence.

## Honest limits

- Example/dev-server deployment, not a production hosting setup: run
  behind a real server + TLS, set `SPANSTACK_AUTH_SECRET`, back up the
  SQLite file and media directory.
- Markdown is a safe subset (no tables/footnotes/raw HTML by design).
- Media is local-disk storage; no image resizing/thumbnails.
- Comment anti-spam is moderation + rate limiting only (no CAPTCHA).
- Email verification/password-reset mailers are not configured here.
