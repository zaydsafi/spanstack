# Spanstack CMS

A large full-stack content management system built with the **Spanstack
Framework itself** — public website, blog, admin panel, roles, media
library, comments, menus, settings, RSS/sitemap and a REST API. No build
step, no third-party Python dependencies (stdlib + Spanstack packages).

## Run it

From the Spanstack repo root:

```bash
SPANSTACK_SEED_DEMO=1 uv run python examples/spanstack-cms/run.py
# or: uv run spanstack dev --app examples/spanstack-cms/routes.py:app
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
`DATABASE_URL` / `CMS_MEDIA_DIR` to relocate the SQLite file (default
`cms.sqlite3` in the example root) / uploads (default `app/media/`).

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

**Admin panel** (`.spans` view shell + vanilla JS + real `@spanstack/client` / `@spanstack/auth`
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

**Content engine** (`app/support/content.py`)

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
| `spanstack-templates` | Server-rendered public site (autoescape; layout/card templates in the controller) |
| `spanstack-mvc` | Admin shell `.spans` views (`app/views/`, `ViewEngine`) |
| `spanstack-http` | Request/response, CORS, security headers, rate limiting, multipart uploads |
| `@spanstack/client`, `@spanstack/auth` | Admin panel SDKs (served at `/sdk`) |
| `spanstack-cli` | Dev server (`run.py` / `spanstack dev`) |

## Structure (MVC)

```
app/
  models/cms.py           ORM models (re-exported from app/models/__init__.py)
  controllers/main.py     create_app(): public site, APIs, admin shell/assets
  views/layouts/admin.spans  Admin layout (head, stylesheet, script)
  views/admin.spans       Admin panel shell rendered at /admin
  support/content.py      Markdown/slug content engine
  media/                  Uploads (CMS_MEDIA_DIR overrides)
public/css/styles.css     served at /admin/styles.css
public/js/main.js         served at /admin/main.js
routes.py                 entry point: create_app + app (spanstack dev)
run.py                    one-command runner
tests/                    pytest suite
```

The public site pages keep their existing server rendering
(`spanstack-templates` layout/card templates in the controller);
only the admin shell is a `.spans` view. `create_app(public_dir=...)`
overrides the `public/` assets directory (`frontend_dir=` is kept as a
deprecated alias for it), and `views_dir=` overrides `app/views/`.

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
