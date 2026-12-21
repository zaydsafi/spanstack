# __APP_TITLE__

A ready-made social network built with the **Spanstack Framework**:
profiles with usernames, follows (including private-account follow
requests), a home feed, likes, comments, bookmarks, @mentions,
blocks and mutes.

## Run

```bash
SPANSTACK_SEED_DEMO=1 python3 run.py   # http://127.0.0.1:8000
```

Only Python 3.11+ is needed — the framework and JS SDKs are vendored
into `vendor/` and `sdk/` at generation time. Data persists in
`data/app.sqlite3`. Set `SPANSTACK_AUTH_SECRET` in production so
login tokens survive restarts, and drop `SPANSTACK_SEED_DEMO` there.

## Demo accounts (seed mode only)

| Email | Password | Username |
| --- | --- | --- |
| `demo@demo.local` | `demo-password-123` | `@demo` |
| `sara@demo.local` | `demo-password-123` | `@sara` |
| `omar@demo.local` | `demo-password-123` | `@omar` |

Seeded with follows between all three, 5 posts (with mentions),
likes, comments and a bookmark.

## Features

- **Profiles:** unique username (auto-derived from your name, changeable
  in Settings; duplicates get a 409), display name, bio, and a
  private-account toggle.
- **Follows:** follow/unfollow public accounts instantly; private
  accounts get follow requests you approve or reject. Going public
  approves all pending requests. Private posts are visible only to
  approved followers.
- **Posts & feed:** posts up to 500 characters; `@username` mentions
  are parsed and notify the mentioned user. The home feed merges your
  posts with followed accounts, newest first (fan-out on read, so
  follows/mutes/blocks apply immediately), paginated with
  `limit`/`offset`.
- **Interactions:** like (typed reactions supported by the API),
  comments, bookmarks, delete your own posts/comments.
- **Safety:** block (severs follows both ways; blocked users cannot
  view, follow, like or comment, and disappear from discovery) and
  mute (hides from your feed, keeps the follow).
- **Discovery:** search people by username or name. Guests only see a
  landing page with member/post counts — feed, posts and profiles
  require an account.
- In-app notifications for follows, requests, mentions, comments and
  reactions (bell in the top bar). No email is sent.
- Auth (register/login/refresh), 4 starter UI locales (en/es/ar/fa)
  from the shared Spanstack shell.

## How it is built

Domain logic comes from **spanstack-social**: a `SocialGraph` is
rebuilt from the template store on each request and decides follow
status, private/block visibility, feed ordering, reaction toggling
and @mention parsing (`parse_mentions`). Persistence (profiles incl.
username/privacy, follows, requests, posts, comments, reactions,
bookmarks, blocks, mutes) lives as JSON documents in the shared
SQLite store (`app/support/common.py`); mutations are written back after
the graph validates them. The browser UI is vanilla JS in `public/js/` using the
`@spanstack/client`, `auth` and `i18n` SDKs served from `/sdk/...` —
no build step.

## API (all JSON, `{success, data}` envelope, Bearer auth unless noted)

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/discovery` | Public member/post counts (guests) |
| GET | `/api/social/me` | My enriched profile |
| PATCH | `/api/social/profile` | Username/display name/bio/private |
| GET | `/api/discover?q=` | Search/list people |
| GET | `/api/users/{id}` | Profile + follow status |
| GET | `/api/users/{id}/posts` | Their posts (`locked: true` if private) |
| POST/DELETE | `/api/users/{id}/follow` | Follow (or request) / unfollow |
| GET | `/api/follow-requests` | Incoming requests |
| POST | `/api/follow-requests/{id}/approve` · `/reject` | Decide a request |
| POST/DELETE | `/api/users/{id}/block` · `/mute` | Block/mute toggles |
| GET | `/api/blocks` · `/api/mutes` | My blocked/muted lists |
| POST | `/api/posts` | Create post (≤500 chars, mentions parsed) |
| GET | `/api/feed?limit=&offset=` | Home feed (own + followed) |
| GET/DELETE | `/api/posts/{id}` | View / delete own post |
| POST | `/api/posts/{id}/like` | Toggle like (`{type}` for other reactions) |
| GET/POST | `/api/posts/{id}/comments` | List / add comments |
| DELETE | `/api/comments/{id}` | Delete own comment |
| POST | `/api/posts/{id}/bookmark` | Toggle bookmark |
| GET | `/api/bookmarks` | My bookmarks |
| GET | `/api/health`, `/api/me`, `/api/notifications` | Shared shell |

## Tests

```bash
python3 -m pytest tests -q   # pip install pytest first
```

## Customize

- **MVC layout:** `app/models/` (Profile/Notification records),
  `app/views/` (.spans layout + home), `app/controllers/main.py`
  (routes/logic), `app/support/common.py` (shared shell),
  `public/` (css/js assets); `routes.py` builds the app and
  `run.py` serves it.
- Post length: `MAX_POST_LENGTH` in `app/controllers/main.py`.
- Username rules: `USERNAME_PATTERN` in `app/controllers/main.py`.
- UI copy and locales: `public/js/main.js` and `MESSAGES` in
  `public/js/shared.js` (starter translations; content strings are
  English — extend per locale).

## Limits (honest starter scope)

- Single-process: the JSON store serializes access with a lock and
  the graph is rebuilt per request — fine for a starter/community
  size, not a large network. Swap the store for ORM models and
  indexed queries to scale out.
- **Bootstrap role:** the very first registered profile gets the
  `admin` role (everyone after is a `member`); it currently only
  labels the account — moderation tools are yours to add.
- Notifications are in-app only — no email/SMS sending is wired up.
- No media uploads, DMs, hashtags or algorithmic ranking (the feed
  is chronological fan-out-on-read).
