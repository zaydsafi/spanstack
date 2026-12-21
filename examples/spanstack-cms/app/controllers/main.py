# Spanstack CMS — controller (MVC): a large full-stack content
# management system built with Spanstack itself.
#
# spanstack-core Application + spanstack-auth (register / login /
# refresh rotation / logout, scrypt hashing, JWT, RBAC roles admin /
# editor / author / subscriber) + spanstack-orm models
# (app/models/cms.py) on spanstack-database (SQLite, persistent) +
# spanstack-validation schemas + spanstack-templates (server-rendered
# public site, autoescaping; the public layout/card templates live
# below) + spanstack-http middleware (CORS, security headers, rate
# limiting). The admin panel shell is a .spans view
# (app/views/admin.spans in app/views/layouts/admin.spans, rendered by
# spanstack-mvc ViewEngine at /admin); its CSS/JS live in public/ and
# are served at /admin/styles.css and /admin/main.js, using the real
# @spanstack/client + @spanstack/auth SDKs (served at /sdk) — no build
# step. Uploads go to app/media/ by default.
#
# Run from the repository root:
#   uv run spanstack dev --app examples/spanstack-cms/routes.py:app
# then open http://127.0.0.1:8000/  (public site) and /admin (panel).
#
# Environment:
#   DATABASE_URL           default: sqlite file in the example root
#   SPANSTACK_AUTH_SECRET  set it so tokens survive restarts
#   SPANSTACK_ENV          default "development" for this example
#   SPANSTACK_SEED_DEMO=1  seed demo admin + sample content (local only):
#                          admin@spanstack.local / admin-password-123
#   CMS_MEDIA_DIR          upload directory (default app/media/)
#
# First registered user becomes admin; later registrations are
# subscribers until an admin changes their role.
from __future__ import annotations

import html
import mimetypes
import os
import re
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from spanstack_auth import AuthConfig, User, current_user, hash_password, mount_auth
from spanstack_core import Application
from spanstack_database import Database
from spanstack_http import (
    CORSMiddleware,
    HTMLResponse,
    JSONResponse,
    RateLimitMiddleware,
    Request,
    Response,
    SecurityHeadersMiddleware,
)
from spanstack_mvc import ViewEngine
from spanstack_orm import Model
from spanstack_templates import Environment as TemplateEnvironment
from spanstack_templates import Markup
from spanstack_validation import Boolean, Email, Integer, List, Schema, String, ValidationError

from ..models import (
    ALL_MODELS,
    COMMENT_STATUSES,
    PAGE_STATUSES,
    POST_STATUSES,
    ROLE_RANK,
    ROLES,
    ActivityLog,
    Category,
    Comment,
    Media,
    MenuItem,
    Page,
    Post,
    PostTag,
    Setting,
    Tag,
)
from ..support.content import make_excerpt, reading_time_minutes, render_markdown, slugify

EXAMPLE_DIR = Path(__file__).resolve().parents[2]
VIEWS_DIR = EXAMPLE_DIR / "app" / "views"
PUBLIC_DIR = EXAMPLE_DIR / "public"
MEDIA_DIR = EXAMPLE_DIR / "app" / "media"
# Back-compat alias: frontend_dir= now points at the public-assets
# directory (public/, holding css/ and js/) instead of frontend/.
FRONTEND_DIR = PUBLIC_DIR
_REPO_SDK = EXAMPLE_DIR.parents[1] / "packages" / "spanstack-frontend" / "js"
JS_SDK_DIR = _REPO_SDK if _REPO_SDK.is_dir() else EXAMPLE_DIR / "sdk"

SETTING_DEFAULTS: dict[str, str] = {
    "site_title": "Spanstack CMS",
    "site_tagline": "Build Anything. Connect Everything.",
    "posts_per_page": "10",
    "comments_enabled": "1",
    "registration_enabled": "1",
}
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
ALLOWED_UPLOADS = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".pdf": "application/pdf",
    ".txt": "text/plain",
    ".md": "text/markdown",
}
# Magic-byte signatures for raster images (content-type defense).
_MAGIC = {
    ".png": b"\x89PNG\r\n\x1a\n",
    ".jpg": b"\xff\xd8\xff",
    ".jpeg": b"\xff\xd8\xff",
    ".gif": b"GIF8",
    ".pdf": b"%PDF",
}

POST_SCHEMA = Schema(
    {
        "title": String(min_length=1, max_length=240),
        "slug": String(required=False, max_length=200, default=""),
        "excerpt": String(required=False, max_length=500, default="", strip=False),
        "body": String(required=False, max_length=100_000, default="", strip=False),
        "status": String(required=False, choices=list(POST_STATUSES), default="draft"),
        "featured_image": String(required=False, max_length=500, default=""),
        "seo_title": String(required=False, max_length=240, default=""),
        "seo_description": String(required=False, max_length=500, default="", strip=False),
        "category_id": Integer(required=False, allow_none=True, default=None),
        "tag_ids": List(Integer(), required=False, default=[]),
        "publish_at": String(required=False, allow_none=True, default=None),
    }
)
PAGE_SCHEMA = Schema(
    {
        "title": String(min_length=1, max_length=240),
        "slug": String(required=False, max_length=200, default=""),
        "body": String(required=False, max_length=100_000, default="", strip=False),
        "status": String(required=False, choices=list(PAGE_STATUSES), default="draft"),
        "seo_title": String(required=False, max_length=240, default=""),
        "seo_description": String(required=False, max_length=500, default="", strip=False),
        "sort_order": Integer(required=False, default=0),
    }
)
CATEGORY_SCHEMA = Schema(
    {
        "name": String(min_length=1, max_length=120),
        "slug": String(required=False, max_length=180, default=""),
        "description": String(required=False, max_length=500, default="", strip=False),
    }
)
TAG_SCHEMA = Schema(
    {
        "name": String(min_length=1, max_length=80),
        "slug": String(required=False, max_length=180, default=""),
    }
)
COMMENT_SCHEMA = Schema(
    {
        "author_name": String(min_length=1, max_length=120),
        "author_email": Email(required=False, default=""),
        "body": String(min_length=1, max_length=3000, strip=False),
    }
)
MENU_SCHEMA = Schema(
    {
        "label": String(min_length=1, max_length=120),
        "url": String(min_length=1, max_length=500),
        "location": String(required=False, choices=["header", "footer"], default="header"),
        "sort_order": Integer(required=False, default=0),
    }
)
SETTINGS_SCHEMA = Schema(
    {
        "site_title": String(required=False, min_length=1, max_length=120),
        "site_tagline": String(required=False, max_length=240),
        "posts_per_page": Integer(required=False, min_value=1, max_value=100),
        "comments_enabled": Boolean(required=False),
        "registration_enabled": Boolean(required=False),
    }
)


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def success(data: Any, status: int = 200) -> JSONResponse:
    return JSONResponse({"success": True, "data": data}, status_code=status)


def failure(status: int, message: str, errors: dict[str, list[str]] | None = None) -> JSONResponse:
    body: dict[str, Any] = {"success": False, "error": {"status": status, "message": message}}
    if errors is not None:
        body["errors"] = errors
    return JSONResponse(body, status_code=status)


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else (str(value) if value else None)


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def _like(term: str) -> str:
    return "%" + term.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"


# ---------------------------------------------------------------- settings
def get_settings() -> dict[str, str]:
    values = dict(SETTING_DEFAULTS)
    for row in Setting.query().get():
        if row.key in values:
            values[row.key] = row.value or ""
    return values


def set_setting(key: str, value: str) -> None:
    row = Setting.query().where("key", key).first()
    if row is None:
        Setting.create(key=key, value=value)
    else:
        row.value = value
        row.save()


def log_activity(
    user_id: int | None,
    action: str,
    subject_type: str = "",
    subject_id: int | None = None,
    detail: str = "",
) -> None:
    ActivityLog.create(
        user_id=user_id,
        action=action,
        subject_type=subject_type,
        subject_id=subject_id,
        detail=detail[:500],
    )


def unique_slug(model: Any, base: str, exclude_id: int | None = None) -> str:
    slug, n = base, 2
    while True:
        query = model.query().where("slug", slug)
        if exclude_id is not None:
            query = query.where("id", "!=", exclude_id)
        if query.first() is None:
            return slug
        slug = f"{base}-{n}"
        n += 1


# ------------------------------------------------------------ serializers
def user_dict(user: Any) -> dict[str, Any]:
    roles = user.role_names() if hasattr(user, "role_names") else []
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "roles": roles,
        "role": max(roles, key=lambda r: ROLE_RANK.get(r, 0), default="subscriber"),
        "is_active": bool(user.is_active),
    }


def category_dict(c: Category) -> dict[str, Any]:
    return {
        "id": c.id,
        "name": c.name,
        "slug": c.slug,
        "description": c.description or "",
        "post_count": Post.query().where("category_id", c.id).count(),
    }


def tag_dict(t: Tag) -> dict[str, Any]:
    return {
        "id": t.id,
        "name": t.name,
        "slug": t.slug,
        "post_count": PostTag.query().where("tag_id", t.id).count(),
    }


def post_tags(post_id: int) -> list[Tag]:
    ids = [link.tag_id for link in PostTag.query().where("post_id", post_id).get()]
    return [t for t in (Tag.find(i) for i in ids) if t is not None]


def post_dict(post: Post, *, full: bool = False) -> dict[str, Any]:
    author = User.find(post.author_id)
    category = Category.find(post.category_id) if post.category_id else None
    data: dict[str, Any] = {
        "id": post.id,
        "title": post.title,
        "slug": post.slug,
        "excerpt": post.excerpt or make_excerpt(post.body or ""),
        "status": post.status,
        "featured_image": post.featured_image or "",
        "seo_title": post.seo_title or "",
        "seo_description": post.seo_description or "",
        "category": category_dict(category) if category else None,
        "category_id": post.category_id,
        "tags": [tag_dict(t) for t in post_tags(post.id)],
        "author": {"id": author.id, "name": author.name} if author else None,
        "author_id": post.author_id,
        "publish_at": _iso(post.publish_at),
        "created_at": _iso(post.created_at),
        "updated_at": _iso(post.updated_at),
        "reading_time": reading_time_minutes(post.body or ""),
        "comment_count": Comment.query()
        .where("post_id", post.id)
        .where("status", "approved")
        .count(),
        "url": f"/post/{post.slug}",
    }
    if full:
        data["body"] = post.body or ""
        data["body_html"] = render_markdown(post.body or "")
    return data


def page_dict(page: Page, *, full: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": page.id,
        "title": page.title,
        "slug": page.slug,
        "status": page.status,
        "seo_title": page.seo_title or "",
        "seo_description": page.seo_description or "",
        "sort_order": page.sort_order,
        "author_id": page.author_id,
        "created_at": _iso(page.created_at),
        "updated_at": _iso(page.updated_at),
        "url": f"/page/{page.slug}",
    }
    if full:
        data["body"] = page.body or ""
        data["body_html"] = render_markdown(page.body or "")
    return data


def comment_dict(c: Comment) -> dict[str, Any]:
    post = Post.find(c.post_id)
    return {
        "id": c.id,
        "post_id": c.post_id,
        "post_title": post.title if post else None,
        "author_name": c.author_name,
        "author_email": c.author_email or "",
        "body": c.body or "",
        "status": c.status,
        "created_at": _iso(c.created_at),
    }


def media_dict(m: Media) -> dict[str, Any]:
    return {
        "id": m.id,
        "filename": m.filename,
        "original_name": m.original_name or "",
        "content_type": m.content_type,
        "size": m.size,
        "alt_text": m.alt_text or "",
        "url": f"/media/{m.filename}",
        "created_at": _iso(m.created_at),
    }


def is_public(post: Post) -> bool:
    """Published now, or scheduled whose publish_at has arrived."""
    if post.status == "published":
        return post.publish_at is None or post.publish_at <= _now()
    if post.status == "scheduled":
        return post.publish_at is not None and post.publish_at <= _now()
    return False


def public_posts_query() -> Any:
    # Scheduled posts are required to carry publish_at (enforced on save),
    # so "published/scheduled and due" is exactly the public set.
    now = _now()
    return (
        Post.query()
        .where_in("status", ["published", "scheduled"])
        .where_group(lambda q: q.where_null("publish_at").or_where("publish_at", "<=", now))
    )


# ------------------------------------------------------------------- seed
def seed_demo() -> None:
    """Demo admin + sample content (SPANSTACK_SEED_DEMO=1, local only)."""
    admin = User.query().where("email", "admin@spanstack.local").first()
    if admin is None:
        admin = User.create(
            name="Demo Admin",
            email="admin@spanstack.local",
            password_hash=hash_password("admin-password-123"),
        )
        admin.assign_role("admin")
    if Post.query().count():
        return
    cats = {}
    for name, desc in [
        ("Announcements", "News from the Spanstack team"),
        ("Tutorials", "Learn Spanstack step by step"),
        ("Engineering", "Deep dives and design notes"),
    ]:
        cats[name] = Category.create(name=name, slug=slugify(name), description=desc)
    tags = {}
    for name in ["spanstack", "python", "web", "cms", "release"]:
        tags[name] = Tag.create(name=name, slug=slugify(name))
    samples = [
        (
            "Welcome to Spanstack CMS",
            "Announcements",
            ["spanstack", "cms", "release"],
            "## Hello, world\n\nThis site runs on **Spanstack**, your own full-stack "
            "framework. Edit this post in the [admin panel](/admin), or write a new one.\n\n"
            "- Markdown with live preview\n- Roles: admin, editor, author, subscriber\n"
            "- Media library, comments, menus, settings\n\n> Build Anything. Connect Everything.",
        ),
        (
            "Getting started with Spanstack",
            "Tutorials",
            ["spanstack", "python", "web"],
            "## One command\n\n```\n"
            "uv run spanstack dev --app examples/spanstack-cms/routes.py:app\n```\n\n"
            "Spanstack gives you routing, auth, ORM, validation, templates and a "
            "JavaScript SDK in one ecosystem. This CMS uses all of them.",
        ),
        (
            "Why we built our own framework",
            "Engineering",
            ["spanstack", "engineering"],
            "## Ownership\n\nA framework you own is a framework you understand. "
            "Every layer here — *auth*, *ORM*, *templates* — is Spanstack code you can read.",
        ),
        (
            "Draft: roadmap notes",
            "Engineering",
            ["spanstack"],
            "This draft is **not public**. Publish it from the admin panel to see it here.",
        ),
    ]
    for title, cat, tag_names, body in samples:
        status = "draft" if title.startswith("Draft") else "published"
        post = Post(
            title=title,
            slug=unique_slug(Post, slugify(title)),
            body=body,
            excerpt=make_excerpt(body),
            status=status,
            category_id=cats[cat].id,
            publish_at=_now(),
        )
        post.author_id = admin.id
        post.save()
        for tag_name in tag_names:
            if tag_name in tags:
                PostTag.create(post_id=post.id, tag_id=tags[tag_name].id)
    for title, body in [
        (
            "About",
            "## About this site\n\nSpanstack CMS is a complete content "
            "management system built with the Spanstack Framework.",
        ),
        (
            "Contact",
            "## Contact\n\nReach the team through the admin panel, or leave a comment on any post.",
        ),
    ]:
        page = Page(title=title, slug=slugify(title), body=body, status="published")
        page.author_id = admin.id
        page.save()
    if not MenuItem.query().count():
        for i, (label, url, loc) in enumerate(
            [
                ("Home", "/", "header"),
                ("Blog", "/blog", "header"),
                ("About", "/page/about", "header"),
                ("Contact", "/page/contact", "header"),
                ("Admin", "/admin", "header"),
                ("RSS", "/rss.xml", "footer"),
            ]
        ):
            MenuItem.create(label=label, url=url, location=loc, sort_order=i)
    log_activity(admin.id, "seed.demo", "site", None, "Demo content seeded")


# ------------------------------------------------------- public templates
_PUBLIC_CSS = """
:root{--bg:#101426;--panel:#171d33;--text:#f8fafc;--muted:#94a3b8;--line:#26304f;
--indigo:#6366f1;--violet:#8b5cf6;--cyan:#06b6d4}
*{box-sizing:border-box}body{margin:0;font-family:Inter,system-ui,sans-serif;background:var(--bg);
color:var(--text);line-height:1.65}a{color:var(--cyan);text-decoration:none}a:hover{text-decoration:underline}
header.site{border-bottom:1px solid var(--line);background:rgba(16,20,38,.92);position:sticky;top:0}
.wrap{max-width:960px;margin:0 auto;padding:0 20px}
.nav{display:flex;gap:18px;align-items:center;padding:16px 0;flex-wrap:wrap}
.brand{font-family:'Space
Grotesk',Inter,sans-serif;font-weight:700;font-size:22px;color:var(--text)}
.brand span{background:linear-gradient(90deg,var(--indigo),var(--violet),var(--cyan));
-webkit-background-clip:text;background-clip:text;color:transparent}
.nav nav{display:flex;gap:16px;margin-left:auto;flex-wrap:wrap}.nav nav a{color:var(--muted)}
.hero{padding:56px 0 24px}.hero h1{font-family:'Space Grotesk',sans-serif;font-size:42px;margin:0 0
8px}
.hero p{color:var(--muted);font-size:18px;margin:0}
.card{background:var(--panel);border:1px solid
var(--line);border-radius:14px;padding:22px;margin:16px 0}
.card h2,.card h3{margin:0 0 6px;font-family:'Space Grotesk',sans-serif}.card h2 a,.card h3
a{color:var(--text)}
.meta{color:var(--muted);font-size:14px}.excerpt{color:#cbd5e1}
.badge{display:inline-block;border:1px solid var(--line);border-radius:999px;padding:1px 10px;
font-size:12px;color:var(--cyan);margin-right:6px}
article.body img{max-width:100%;border-radius:10px}pre{background:#0b0f1f;border:1px solid
var(--line);
border-radius:10px;padding:14px;overflow:auto}code{font-family:'JetBrains Mono',monospace}
blockquote{border-left:3px solid var(--violet);margin:16px 0;padding:4px 16px;color:#cbd5e1}
footer.site{border-top:1px solid var(--line);margin-top:56px;padding:24px 0;color:var(--muted)}
input,textarea{width:100%;background:#0b0f1f;border:1px solid var(--line);border-radius:10px;
color:var(--text);padding:11px 13px;margin:6px 0 12px;font:inherit}
button{background:linear-gradient(90deg,var(--indigo),var(--violet));color:#fff;border:0;
border-radius:10px;padding:11px 20px;font:inherit;cursor:pointer}
.comment{border-top:1px solid var(--line);padding:14px 0}.pager{display:flex;gap:14px;margin:24px 0}
.featured{border-color:var(--violet)}
"""

_LAYOUT = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{ title }}</title>
<meta name="description" content="{{ description }}">
<meta property="og:title" content="{{ title }}">
<meta property="og:description" content="{{ description }}">
<meta property="og:type" content="{{ og_type }}">
{% if og_image %}<meta property="og:image" content="{{ og_image }}">{% endif %}
<link rel="alternate" type="application/rss+xml" title="{{ site_title }} RSS" href="/rss.xml">
<style>{{ css }}</style></head><body>
<header class="site"><div class="wrap nav">
<a class="brand" href="/">{{ site_title }}</a>
<nav>{% for item in menu_header %}<a href="{{ item.url }}">{{ item.label }}</a>{% endfor %}</nav>
</div></header>
<main class="wrap">{{ content }}</main>
<footer class="site"><div class="wrap">
<p>{{ site_title }} — {{ site_tagline }}</p>
<nav>{% for item in menu_footer %}<a href="{{ item.url }}">{{ item.label }}</a> · {% endfor %}
<a href="/rss.xml">RSS</a> · <a href="/sitemap.xml">Sitemap</a></nav>
<p>Powered by Spanstack Framework</p></div></footer>
</body></html>"""

_CARD = """<article class="card{% if post.featured %} featured{% endif %}">
{% if post.featured_image %}<img src="{{ post.featured_image }}" alt=""
style="max-width:100%;border-radius:10px">{% endif %}
<h{{ level }}><a href="{{ post.url }}">{{ post.title }}</a></h{{ level }}>
<p class="meta">{% if post.author %}by <a href="/author/{{ post.author.id }}">{{ post.author.name
}}</a> · {% endif %}
{{ post.date }} · {{ post.reading_time }} min read
{% if post.category %} · <a href="/category/{{ post.category.slug }}">{{ post.category.name
}}</a>{% endif %}</p>
<p class="excerpt">{{ post.excerpt }}</p>
<p>{% for tag in post.tags %}<a class="badge" href="/tag/{{ tag.slug }}">#{{ tag.name }}</a>{%
endfor %}</p>
</article>"""


class _RegistrationGate:
    """ASGI middleware: registration on/off + first user becomes admin."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        is_register = (
            scope.get("type") == "http"
            and scope.get("method") == "POST"
            and scope.get("path") == "/api/auth/register"
        )
        if (
            is_register
            and User.query().count() > 0
            and get_settings()["registration_enabled"] != "1"
        ):
            body = b'{"success":false,"error":{"status":403,"message":"Registration is disabled"}}'
            await send(
                {
                    "type": "http.response.start",
                    "status": 403,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode()),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return
        status: dict[str, int] = {}

        async def capture(message: Any) -> None:
            if message.get("type") == "http.response.start":
                status["code"] = message.get("status", 0)
            await send(message)

        await self.app(scope, receive, capture if is_register else send)
        if is_register and status.get("code") == 201 and User.query().count() == 1:
            first = User.query().first()
            if first is not None and not first.has_role("admin"):
                first.remove_role("subscriber")
                first.assign_role("admin")
                log_activity(
                    first.id,
                    "user.first_admin",
                    "user",
                    first.id,
                    "First registered user promoted to admin",
                )


def create_app(
    database_url: str | None = None,
    *,
    secret: str | None = None,
    env: str | None = None,
    frontend_dir: Path | None = None,
    public_dir: Path | None = None,
    views_dir: Path | None = None,
    sdk_dir: Path | None = None,
    media_dir: Path | None = None,
    seed_demo_flag: bool | None = None,
) -> Application:
    """Build the application (factory so tests can use a throwaway DB).

    ``public_dir`` overrides the public/ assets directory;
    ``frontend_dir`` is kept as a deprecated alias for it (the old
    frontend/ directory; flat styles.css/main.js layouts still work).
    ``views_dir`` overrides app/views/ (.spans admin shell).
    """
    env = env or os.environ.get("SPANSTACK_ENV", "development")
    database_url = database_url or os.environ.get(
        "DATABASE_URL", f"sqlite:///{EXAMPLE_DIR / 'cms.sqlite3'}"
    )
    db = Database(database_url)
    Model.set_database(db)
    for model in ALL_MODELS:
        model.set_database(db)
    media_root = Path(media_dir or os.environ.get("CMS_MEDIA_DIR", MEDIA_DIR))
    media_root.mkdir(parents=True, exist_ok=True)

    app = Application("spanstack-cms", env=env)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(CORSMiddleware, allow_origins=["*"])
    app.add_middleware(RateLimitMiddleware, limit=900, window=60)
    app.add_middleware(_RegistrationGate)

    auth = mount_auth(
        app,
        db,
        config=AuthConfig(
            secret=secret if secret is not None else os.environ.get("SPANSTACK_AUTH_SECRET"),
            env=env,
            send_verification_email=False,
            default_roles=("subscriber",),
        ),
    )
    for model in ALL_MODELS:
        model.create_table()
    if seed_demo_flag is None:
        seed_demo_flag = os.environ.get("SPANSTACK_SEED_DEMO") == "1"
    if seed_demo_flag:
        seed_demo()

    templates = TemplateEnvironment(templates={"layout": _LAYOUT, "card": _CARD})

    # ---------------------------------------------------------- helpers
    def me(request: Request) -> Any:
        # Authenticate directly: request.state is only populated after an
        # auth middleware runs, and the role guard must check rank itself.
        return current_user(request) or auth.authenticate_request(request)

    def rank(user: Any) -> int:
        if user is None:
            return 0
        return max((ROLE_RANK.get(r, 0) for r in user.role_names()), default=0)

    def guard(min_role: str) -> Any:
        """Route middleware: authenticated + role rank >= min_role."""
        needed = ROLE_RANK[min_role]

        async def middleware(request: Request, nxt: Any) -> Response:
            user = me(request)
            if user is None:
                return failure(401, "Unauthenticated")
            if rank(user) < needed:
                return failure(403, f"Requires role: {min_role}")
            return await nxt(request)

        return [middleware]

    async def validated(request: Request, schema: Schema) -> tuple[dict, JSONResponse | None]:
        try:
            data = await request.json()
        except Exception:
            data = {}
        if not isinstance(data, dict):
            data = {}
        try:
            return schema.validate(data), None
        except ValidationError as exc:
            return {}, failure(422, "Validation failed", exc.errors)

    def pagination(request: Request, default_per_page: int = 10) -> tuple[int, int]:
        try:
            page = max(1, int(request.query_params.get("page") or 1))
            per_page = min(
                100, max(1, int(request.query_params.get("per_page") or default_per_page))
            )
        except ValueError:
            page, per_page = 1, default_per_page
        return page, per_page

    def page_meta(result: dict) -> dict[str, Any]:
        return {
            "total": result["total"],
            "page": result["page"],
            "per_page": result["per_page"],
            "pages": result["pages"],
            "has_next": result["has_next"],
            "has_previous": result["has_previous"],
        }

    def menus() -> dict[str, list[dict[str, Any]]]:
        out: dict[str, list[dict[str, Any]]] = {"header": [], "footer": []}
        for item in MenuItem.query().order_by("sort_order").order_by("id").get():
            out[item.location].append(
                {
                    "id": item.id,
                    "label": item.label,
                    "url": item.url,
                    "location": item.location,
                    "sort_order": item.sort_order,
                }
            )
        if not out["header"]:
            out["header"] = [
                {"label": "Home", "url": "/"},
                {"label": "Blog", "url": "/blog"},
                {"label": "Admin", "url": "/admin"},
            ]
        return out

    def render_page(
        content_html: str,
        *,
        title: str,
        description: str = "",
        og_type: str = "website",
        og_image: str = "",
        status: int = 200,
    ) -> HTMLResponse:
        settings = get_settings()
        menu = menus()
        body = templates.render(
            "layout",
            {
                "title": title,
                "description": description or settings["site_tagline"],
                "og_type": og_type,
                "og_image": og_image,
                "css": Markup(_PUBLIC_CSS),
                "site_title": settings["site_title"],
                "site_tagline": settings["site_tagline"],
                "menu_header": menu["header"],
                "menu_footer": menu["footer"],
                "content": Markup(content_html),
            },
        )
        return HTMLResponse(body, status_code=status)

    def card(post: Post, *, level: int = 2, featured: bool = False) -> str:
        data = post_dict(post)
        data["featured"] = featured
        data["date"] = (post.publish_at or post.created_at or _now()).strftime("%Y-%m-%d")
        return templates.render("card", {"post": data, "level": level})

    def not_found_page(what: str = "Page") -> HTMLResponse:
        return render_page(
            f'<section class="hero"><h1>404</h1><p>{html.escape(what)} not found. '
            f'<a href="/">Go home</a></p></section>',
            title="404 — Not Found",
            status=404,
        )

    # ------------------------------------------------------------- health
    @app.get("/api/health")
    async def health() -> JSONResponse:
        return success({"status": "ok", "app": "spanstack-cms"})

    @app.get("/api/site")
    async def site_info() -> JSONResponse:
        settings = get_settings()
        return success(
            {
                "title": settings["site_title"],
                "tagline": settings["site_tagline"],
                "comments_enabled": settings["comments_enabled"] == "1",
                "registration_enabled": settings["registration_enabled"] == "1",
                "menus": menus(),
                "categories": [category_dict(c) for c in Category.query().order_by("name").get()],
                "tags": [tag_dict(t) for t in Tag.query().order_by("name").get()],
            }
        )

    # --------------------------------------------------------- public API
    def filtered_public_posts(request: Request) -> Any:
        query = public_posts_query()
        params = request.query_params
        search = (params.get("search") or "").strip()
        if search:
            pattern = _like(search)
            query = query.where_group(
                lambda q: (
                    q.where_like("title", pattern, escape="!")
                    .or_where_like("body", pattern, escape="!")
                    .or_where_like("excerpt", pattern, escape="!")
                )
            )
        if params.get("category"):
            cat = Category.query().where("slug", params["category"]).first()
            query = query.where("category_id", cat.id if cat else -1)
        if params.get("tag"):
            tag = Tag.query().where("slug", params["tag"]).first()
            ids = [
                link.post_id
                for link in PostTag.query().where("tag_id", tag.id if tag else -1).get()
            ]
            query = query.where_in("id", ids or [-1])
        if params.get("author"):
            try:
                query = query.where("author_id", int(params["author"]))
            except ValueError:
                query = query.where("author_id", -1)
        return query.order_by("publish_at", "desc").order_by("id", "desc")

    @app.get("/api/posts")
    async def public_post_list(request: Request) -> JSONResponse:
        settings = get_settings()
        page, per_page = pagination(request, int(settings["posts_per_page"] or 10))
        result = filtered_public_posts(request).paginate(page, per_page)
        return success(
            {"posts": [post_dict(p) for p in result["data"]], "pagination": page_meta(result)}
        )

    @app.get("/api/posts/{slug}")
    async def public_post(request: Request, slug: str) -> JSONResponse:
        post = Post.query().where("slug", slug).first()
        if post is None or not is_public(post):
            return failure(404, "Post not found")
        related_query = public_posts_query().where("id", "!=", post.id)
        if post.category_id:
            related_query = related_query.where("category_id", post.category_id)
        related = related_query.order_by("publish_at", "desc").limit(3).get()
        comments = (
            Comment.query()
            .where("post_id", post.id)
            .where("status", "approved")
            .order_by("created_at")
            .get()
        )
        return success(
            {
                "post": post_dict(post, full=True),
                "related": [post_dict(p) for p in related],
                "comments": [comment_dict(c) for c in comments],
                "comments_enabled": get_settings()["comments_enabled"] == "1",
            }
        )

    @app.get("/api/pages/{slug}")
    async def public_page_api(request: Request, slug: str) -> JSONResponse:
        page = Page.query().where("slug", slug).where("status", "published").first()
        if page is None:
            return failure(404, "Page not found")
        return success({"page": page_dict(page, full=True)})

    @app.get("/api/categories")
    async def public_categories() -> JSONResponse:
        return success(
            {"categories": [category_dict(c) for c in Category.query().order_by("name").get()]}
        )

    @app.get("/api/tags")
    async def public_tags() -> JSONResponse:
        return success({"tags": [tag_dict(t) for t in Tag.query().order_by("name").get()]})

    # Comment submission: public, validated, rate-limited per client.
    _comment_hits: dict[str, list[float]] = {}

    @app.post("/api/posts/{slug}/comments")
    async def submit_comment(request: Request, slug: str) -> JSONResponse:
        if get_settings()["comments_enabled"] != "1":
            return failure(403, "Comments are disabled")
        post = Post.query().where("slug", slug).first()
        if post is None or not is_public(post):
            return failure(404, "Post not found")
        client = request.client[0] if request.client else "unknown"
        now_ts = _now().timestamp()
        hits = [t for t in _comment_hits.get(client, []) if now_ts - t < 60]
        if len(hits) >= 10:
            return failure(429, "Too many comments; please wait a minute")
        hits.append(now_ts)
        _comment_hits[client] = hits
        data, error = await validated(request, COMMENT_SCHEMA)
        if error is not None:
            return error
        user = me(request)
        comment = Comment(
            post_id=post.id,
            author_name=data["author_name"],
            author_email=data.get("author_email") or "",
            body=data["body"].strip(),
            status="pending",
        )
        comment.user_id = user.id if user else None
        comment.save()
        log_activity(
            user.id if user else None,
            "comment.submit",
            "comment",
            comment.id,
            f"On post {post.slug}",
        )
        return success(
            {"comment": comment_dict(comment), "message": "Comment submitted for moderation"},
            status=201,
        )

    # -------------------------------------------------------- public site
    @app.get("/")
    async def home(request: Request) -> HTMLResponse:
        settings = get_settings()
        posts = (
            public_posts_query()
            .order_by("publish_at", "desc")
            .order_by("id", "desc")
            .limit(11)
            .get()
        )
        featured, latest = posts[:1], posts[1:]
        parts = [
            f'<section class="hero"><h1>{html.escape(settings["site_title"])}</h1>'
            f"<p>{html.escape(settings['site_tagline'])}</p></section>"
        ]
        if featured:
            parts.append("<h2>Featured</h2>" + card(featured[0], featured=True))
        parts.append("<h2>Latest posts</h2>")
        parts.extend(card(p, level=3) for p in latest)
        if not posts:
            parts.append(
                '<div class="card"><p>No posts yet. '
                '<a href="/admin">Open the admin panel</a> '
                "to publish the first one.</p></div>"
            )
        parts.append('<p><a href="/blog">Browse all posts →</a></p>')
        return render_page("".join(parts), title=settings["site_title"])

    @app.get("/blog")
    async def blog(request: Request) -> HTMLResponse:
        settings = get_settings()
        page, per_page = pagination(request, int(settings["posts_per_page"] or 10))
        result = filtered_public_posts(request).paginate(page, per_page)
        search = html.escape(request.query_params.get("search") or "", quote=True)
        parts = [
            '<section class="hero"><h1>Blog</h1></section>',
            f'<form method="get" action="/blog"><input name="search" '
            f'placeholder="Search posts…" value="{search}">'
            f'<button type="submit">Search</button></form>',
        ]
        parts.extend(card(p) for p in result["data"])
        if not result["data"]:
            parts.append('<div class="card"><p>No posts found.</p></div>')
        pager = []
        if result["has_previous"]:
            pager.append(f'<a href="/blog?page={page - 1}">← Newer</a>')
        if result["has_next"]:
            pager.append(f'<a href="/blog?page={page + 1}">Older →</a>')
        if pager:
            parts.append(f'<div class="pager">{" ".join(pager)}</div>')
        return render_page("".join(parts), title=f"Blog — {settings['site_title']}")

    @app.get("/post/{slug}")
    async def post_page(request: Request, slug: str) -> HTMLResponse:
        post = Post.query().where("slug", slug).first()
        if post is None or not is_public(post):
            return not_found_page("Post")
        data = post_dict(post, full=True)
        settings = get_settings()
        date = (post.publish_at or post.created_at or _now()).strftime("%Y-%m-%d")
        author = data["author"] or {"id": 0, "name": "Unknown"}
        parts = [
            f'<article><section class="hero"><h1>{html.escape(post.title)}</h1>'
            f'<p class="meta">by <a href="/author/{author["id"]}">'
            f"{html.escape(author['name'])}</a> · {date} · "
            f"{data['reading_time']} min read</p></section>"
        ]
        if post.featured_image:
            parts.append(
                f'<img src="{html.escape(post.featured_image, quote=True)}" '
                f'alt="" style="max-width:100%;border-radius:12px">'
            )
        parts.append(f'<div class="body">{data["body_html"]}</div>')
        if data["tags"]:
            parts.append(
                "<p>"
                + "".join(
                    f'<a class="badge" href="/tag/{t["slug"]}">#{html.escape(t["name"])}</a>'
                    for t in data["tags"]
                )
                + "</p>"
            )
        related_query = public_posts_query().where("id", "!=", post.id)
        if post.category_id:
            related_query = related_query.where("category_id", post.category_id)
        related = related_query.order_by("publish_at", "desc").limit(3).get()
        if related:
            parts.append("<h2>Related posts</h2>" + "".join(card(p, level=3) for p in related))
        comments = (
            Comment.query()
            .where("post_id", post.id)
            .where("status", "approved")
            .order_by("created_at")
            .get()
        )
        parts.append(f"<h2>Comments ({len(comments)})</h2>")
        for c in comments:
            when = (c.created_at or _now()).strftime("%Y-%m-%d")
            parts.append(
                f'<div class="comment"><p class="meta"><strong>'
                f"{html.escape(c.author_name)}</strong> · {when}</p>"
                f"<p>{html.escape(c.body or '')}</p></div>"
            )
        if settings["comments_enabled"] == "1":
            parts.append(
                f'<form id="comment-form"><h3>Leave a comment</h3>'
                f'<input name="author_name" placeholder="Your name" required maxlength="120">'
                f'<input name="author_email" type="email" placeholder="Email (optional)">'
                f'<textarea name="body" placeholder="Your comment" required rows="4"></textarea>'
                f'<button type="submit">Submit for moderation</button>'
                f'<p class="meta" id="comment-msg"></p></form>'
                f'<script>document.getElementById("comment-form").addEventListener("submit",'
                f"async e=>{{e.preventDefault();const f=new FormData(e.target);"
                f'const r=await fetch("/api/posts/{post.slug}/comments",{{method:"POST",'
                f'headers:{{"content-type":"application/json"}},body:JSON.stringify('
                f"Object.fromEntries(f))}});const d=await r.json();"
                f'document.getElementById("comment-msg").textContent='
                f'r.ok?"Thanks! Your comment is awaiting moderation.":'
                f'(d.error?.message||"Could not submit.");if(r.ok)e.target.reset();}});</script>'
            )
        else:
            parts.append('<p class="meta">Comments are disabled.</p>')
        parts.append("</article>")
        return render_page(
            "".join(parts),
            title=post.seo_title or f"{post.title} — {settings['site_title']}",
            description=post.seo_description or data["excerpt"],
            og_type="article",
            og_image=post.featured_image or "",
        )

    @app.get("/page/{slug}")
    async def static_page(request: Request, slug: str) -> HTMLResponse:
        page = Page.query().where("slug", slug).where("status", "published").first()
        if page is None:
            return not_found_page("Page")
        settings = get_settings()
        content = (
            f'<section class="hero"><h1>{html.escape(page.title)}</h1></section>'
            f'<div class="body">{render_markdown(page.body or "")}</div>'
        )
        return render_page(
            content,
            title=page.seo_title or f"{page.title} — {settings['site_title']}",
            description=page.seo_description or make_excerpt(page.body or ""),
        )

    @app.get("/category/{slug}")
    async def category_archive(request: Request, slug: str) -> HTMLResponse:
        cat = Category.query().where("slug", slug).first()
        if cat is None:
            return not_found_page("Category")
        posts = (
            public_posts_query().where("category_id", cat.id).order_by("publish_at", "desc").get()
        )
        parts = [
            f'<section class="hero"><h1>{html.escape(cat.name)}</h1>'
            f"<p>{html.escape(cat.description or '')}</p></section>"
        ]
        parts.extend(card(p) for p in posts)
        if not posts:
            parts.append('<div class="card"><p>No posts in this category yet.</p></div>')
        return render_page("".join(parts), title=f"{cat.name} — {get_settings()['site_title']}")

    @app.get("/tag/{slug}")
    async def tag_archive(request: Request, slug: str) -> HTMLResponse:
        tag = Tag.query().where("slug", slug).first()
        if tag is None:
            return not_found_page("Tag")
        ids = [link.post_id for link in PostTag.query().where("tag_id", tag.id).get()]
        posts = (
            public_posts_query().where_in("id", ids or [-1]).order_by("publish_at", "desc").get()
        )
        parts = [f'<section class="hero"><h1>#{html.escape(tag.name)}</h1></section>']
        parts.extend(card(p) for p in posts)
        if not posts:
            parts.append('<div class="card"><p>No posts with this tag yet.</p></div>')
        return render_page("".join(parts), title=f"#{tag.name} — {get_settings()['site_title']}")

    @app.get("/author/{id:int}")
    async def author_archive(request: Request, id: int) -> HTMLResponse:
        author = User.find(id)
        if author is None:
            return not_found_page("Author")
        posts = public_posts_query().where("author_id", id).order_by("publish_at", "desc").get()
        parts = [
            f'<section class="hero"><h1>{html.escape(author.name)}</h1>'
            f"<p>{len(posts)} published post(s)</p></section>"
        ]
        parts.extend(card(p) for p in posts)
        return render_page("".join(parts), title=f"{author.name} — {get_settings()['site_title']}")

    @app.get("/rss.xml")
    async def rss(request: Request) -> Response:
        settings = get_settings()
        base = str(request.headers.get("host") or "127.0.0.1:8000")
        posts = public_posts_query().order_by("publish_at", "desc").limit(20).get()
        items = []
        for p in posts:
            when = (p.publish_at or p.created_at or _now()).strftime("%a, %d %b %Y %H:%M:%S GMT")
            items.append(
                f"<item><title>{xml_escape(p.title)}</title>"
                f"<link>http://{base}/post/{p.slug}</link>"
                f"<guid>http://{base}/post/{p.slug}</guid>"
                f"<pubDate>{when}</pubDate>"
                f"<description>{xml_escape(p.excerpt or make_excerpt(p.body or ''))}"
                f"</description></item>"
            )
        body = (
            f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>'
            f"<title>{xml_escape(settings['site_title'])}</title>"
            f"<link>http://{base}/</link>"
            f"<description>{xml_escape(settings['site_tagline'])}</description>"
            f"{''.join(items)}</channel></rss>"
        )
        return Response(body, headers={"content-type": "application/rss+xml; charset=utf-8"})

    @app.get("/sitemap.xml")
    async def sitemap(request: Request) -> Response:
        base = str(request.headers.get("host") or "127.0.0.1:8000")
        urls = ["/", "/blog"]
        urls += [f"/post/{p.slug}" for p in public_posts_query().get()]
        urls += [f"/page/{p.slug}" for p in Page.query().where("status", "published").get()]
        urls += [f"/category/{c.slug}" for c in Category.query().get()]
        urls += [f"/tag/{t.slug}" for t in Tag.query().get()]
        body = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            + "".join(f"<url><loc>http://{base}{u}</loc></url>" for u in urls)
            + "</urlset>"
        )
        return Response(body, headers={"content-type": "application/xml; charset=utf-8"})

    @app.get("/robots.txt")
    async def robots(request: Request) -> Response:
        base = str(request.headers.get("host") or "127.0.0.1:8000")
        return Response(
            f"User-agent: *\nAllow: /\nDisallow: /admin\nSitemap: http://{base}/sitemap.xml\n",
            headers={"content-type": "text/plain; charset=utf-8"},
        )

    # ---------------------------------------------------------- admin API
    author_up = guard("author")
    editor_up = guard("editor")
    admin_only = guard("admin")

    @app.get("/api/admin/me", middleware=author_up)
    async def admin_me(request: Request) -> JSONResponse:
        return success({"user": user_dict(me(request))})

    @app.get("/api/admin/dashboard", middleware=author_up)
    async def dashboard(request: Request) -> JSONResponse:
        user = me(request)
        posts_query = Post.query() if rank(user) >= 3 else Post.query().where("author_id", user.id)
        since = _now() - timedelta(days=13)
        recent = Post.query().where("created_at", ">=", since).get()
        chart = []
        for offset in range(13, -1, -1):
            day = (_now() - timedelta(days=offset)).date()
            chart.append(
                {
                    "date": day.isoformat(),
                    "posts": sum(1 for p in recent if p.created_at and p.created_at.date() == day),
                }
            )
        activity = (
            ActivityLog.query().order_by("id", "desc").limit(15).get()
            if rank(user) >= 3
            else ActivityLog.query()
            .where("user_id", user.id)
            .order_by("id", "desc")
            .limit(15)
            .get()
        )
        return success(
            {
                "stats": {
                    "posts": posts_query.count(),
                    "published": public_posts_query().count(),
                    "drafts": Post.query().where("status", "draft").count(),
                    "pages": Page.query().count(),
                    "comments": Comment.query().count(),
                    "pending_comments": Comment.query().where("status", "pending").count(),
                    "users": User.query().count(),
                    "media": Media.query().count(),
                    "categories": Category.query().count(),
                    "tags": Tag.query().count(),
                },
                "chart": chart,
                "recent_posts": [
                    post_dict(p) for p in Post.query().order_by("id", "desc").limit(5).get()
                ],
                "recent_activity": [
                    {
                        "id": a.id,
                        "action": a.action,
                        "detail": a.detail or "",
                        "user_id": a.user_id,
                        "created_at": _iso(a.created_at),
                    }
                    for a in activity
                ],
            }
        )

    # -- posts -----------------------------------------------------------
    def can_edit_post(user: Any, post: Post) -> bool:
        return rank(user) >= 3 or post.author_id == user.id

    def apply_post_data(post: Post, data: dict, *, creating: bool) -> JSONResponse | None:
        publish_at = _parse_dt(data.get("publish_at"))
        if data.get("publish_at") and publish_at is None:
            return failure(
                422, "Validation failed", {"publish_at": ["publish_at must be an ISO date/time"]}
            )
        if data["status"] == "scheduled" and publish_at is None:
            return failure(
                422, "Validation failed", {"publish_at": ["Scheduled posts need a publish date"]}
            )
        if data["status"] == "published" and publish_at is None:
            publish_at = _now()
        if data.get("category_id") is not None and Category.find(data["category_id"]) is None:
            return failure(422, "Validation failed", {"category_id": ["Category does not exist"]})
        base_slug = slugify(data.get("slug") or data["title"], fallback="post")
        post.title = data["title"]
        post.slug = unique_slug(Post, base_slug, exclude_id=None if creating else post.id)
        post.body = data.get("body") or ""
        post.excerpt = (data.get("excerpt") or "").strip() or make_excerpt(post.body)
        post.status = data["status"]
        post.featured_image = data.get("featured_image") or ""
        post.seo_title = data.get("seo_title") or ""
        post.seo_description = data.get("seo_description") or ""
        post.category_id = data.get("category_id")
        post.publish_at = publish_at
        return None

    def sync_tags(post: Post, tag_ids: list[int]) -> None:
        PostTag.query().where("post_id", post.id).delete()
        for tag_id in dict.fromkeys(tag_ids):
            if Tag.find(tag_id) is not None:
                PostTag.create(post_id=post.id, tag_id=tag_id)

    @app.get("/api/admin/posts", middleware=author_up)
    async def admin_posts(request: Request) -> JSONResponse:
        user = me(request)
        query = Post.query() if rank(user) >= 3 else Post.query().where("author_id", user.id)
        status = request.query_params.get("status")
        if status:
            if status not in POST_STATUSES:
                return failure(
                    422,
                    "Validation failed",
                    {"status": [f"status must be one of: {', '.join(POST_STATUSES)}"]},
                )
            query = query.where("status", status)
        search = (request.query_params.get("search") or "").strip()
        if search:
            query = query.where_like("title", _like(search), escape="!")
        page, per_page = pagination(request, 20)
        result = query.order_by("id", "desc").paginate(page, per_page)
        return success(
            {"posts": [post_dict(p) for p in result["data"]], "pagination": page_meta(result)}
        )

    @app.post("/api/admin/posts", middleware=author_up)
    async def admin_create_post(request: Request) -> JSONResponse:
        data, error = await validated(request, POST_SCHEMA)
        if error is not None:
            return error
        user = me(request)
        post = Post(title=data["title"], slug="pending")
        post.author_id = user.id
        problem = apply_post_data(post, data, creating=True)
        if problem is not None:
            return problem
        post.save()
        sync_tags(post, data.get("tag_ids") or [])
        log_activity(user.id, "post.create", "post", post.id, post.title)
        return success({"post": post_dict(post, full=True)}, status=201)

    @app.get("/api/admin/posts/{id:int}", middleware=author_up)
    async def admin_show_post(request: Request, id: int) -> JSONResponse:
        post = Post.find(id)
        if post is None or not can_edit_post(me(request), post):
            return failure(404, "Post not found")
        return success({"post": post_dict(post, full=True)})

    @app.put("/api/admin/posts/{id:int}", middleware=author_up)
    async def admin_update_post(request: Request, id: int) -> JSONResponse:
        post = Post.find(id)
        if post is None or not can_edit_post(me(request), post):
            return failure(404, "Post not found")
        data, error = await validated(request, POST_SCHEMA)
        if error is not None:
            return error
        problem = apply_post_data(post, data, creating=False)
        if problem is not None:
            return problem
        post.save()
        sync_tags(post, data.get("tag_ids") or [])
        log_activity(me(request).id, "post.update", "post", post.id, post.title)
        return success({"post": post_dict(post, full=True)})

    @app.post("/api/admin/posts/{id:int}/publish", middleware=author_up)
    async def admin_publish_post(request: Request, id: int) -> JSONResponse:
        post = Post.find(id)
        if post is None or not can_edit_post(me(request), post):
            return failure(404, "Post not found")
        post.status = "published"
        if post.publish_at is None or post.publish_at > _now():
            post.publish_at = _now()
        post.save()
        log_activity(me(request).id, "post.publish", "post", post.id, post.title)
        return success({"post": post_dict(post, full=True)})

    @app.post("/api/admin/posts/{id:int}/unpublish", middleware=author_up)
    async def admin_unpublish_post(request: Request, id: int) -> JSONResponse:
        post = Post.find(id)
        if post is None or not can_edit_post(me(request), post):
            return failure(404, "Post not found")
        post.status = "draft"
        post.save()
        log_activity(me(request).id, "post.unpublish", "post", post.id, post.title)
        return success({"post": post_dict(post, full=True)})

    @app.delete("/api/admin/posts/{id:int}", middleware=author_up)
    async def admin_delete_post(request: Request, id: int) -> JSONResponse:
        post = Post.find(id)
        if post is None or not can_edit_post(me(request), post):
            return failure(404, "Post not found")
        title = post.title
        PostTag.query().where("post_id", id).delete()
        Comment.query().where("post_id", id).delete()
        post.delete()
        log_activity(me(request).id, "post.delete", "post", id, title)
        return success({"id": id, "deleted": True})

    @app.post("/api/admin/preview", middleware=author_up)
    async def admin_preview(request: Request) -> JSONResponse:
        try:
            data = await request.json()
        except Exception:
            data = {}
        body = data.get("body") if isinstance(data, dict) else ""
        return success({"html": render_markdown(body or "")})

    # -- pages -----------------------------------------------------------
    @app.get("/api/admin/pages", middleware=editor_up)
    async def admin_pages(request: Request) -> JSONResponse:
        page, per_page = pagination(request, 20)
        result = Page.query().order_by("sort_order").order_by("id").paginate(page, per_page)
        return success(
            {"pages": [page_dict(p) for p in result["data"]], "pagination": page_meta(result)}
        )

    @app.post("/api/admin/pages", middleware=editor_up)
    async def admin_create_page(request: Request) -> JSONResponse:
        data, error = await validated(request, PAGE_SCHEMA)
        if error is not None:
            return error
        page = Page(
            title=data["title"],
            slug=unique_slug(Page, slugify(data.get("slug") or data["title"], fallback="page")),
            body=data.get("body") or "",
            status=data["status"],
            seo_title=data.get("seo_title") or "",
            seo_description=data.get("seo_description") or "",
            sort_order=data.get("sort_order") or 0,
        )
        page.author_id = me(request).id
        page.save()
        log_activity(me(request).id, "page.create", "page", page.id, page.title)
        return success({"page": page_dict(page, full=True)}, status=201)

    @app.get("/api/admin/pages/{id:int}", middleware=editor_up)
    async def admin_show_page(request: Request, id: int) -> JSONResponse:
        page = Page.find(id)
        if page is None:
            return failure(404, "Page not found")
        return success({"page": page_dict(page, full=True)})

    @app.put("/api/admin/pages/{id:int}", middleware=editor_up)
    async def admin_update_page(request: Request, id: int) -> JSONResponse:
        page = Page.find(id)
        if page is None:
            return failure(404, "Page not found")
        data, error = await validated(request, PAGE_SCHEMA)
        if error is not None:
            return error
        page.title = data["title"]
        page.slug = unique_slug(
            Page, slugify(data.get("slug") or data["title"], fallback="page"), exclude_id=id
        )
        page.body = data.get("body") or ""
        page.status = data["status"]
        page.seo_title = data.get("seo_title") or ""
        page.seo_description = data.get("seo_description") or ""
        page.sort_order = data.get("sort_order") or 0
        page.save()
        log_activity(me(request).id, "page.update", "page", page.id, page.title)
        return success({"page": page_dict(page, full=True)})

    @app.delete("/api/admin/pages/{id:int}", middleware=editor_up)
    async def admin_delete_page(request: Request, id: int) -> JSONResponse:
        page = Page.find(id)
        if page is None:
            return failure(404, "Page not found")
        title = page.title
        page.delete()
        log_activity(me(request).id, "page.delete", "page", id, title)
        return success({"id": id, "deleted": True})

    # -- categories & tags ------------------------------------------------
    def taxonomy_routes(kind: str, model: Any, schema: Schema, serializer: Any) -> None:
        @app.get(f"/api/admin/{kind}", middleware=author_up, name=f"admin.{kind}.list")
        async def list_items(request: Request) -> JSONResponse:
            items = model.query().order_by("name").get()
            return success({kind: [serializer(i) for i in items]})

        @app.post(f"/api/admin/{kind}", middleware=editor_up, name=f"admin.{kind}.create")
        async def create_item(request: Request) -> JSONResponse:
            data, error = await validated(request, schema)
            if error is not None:
                return error
            fields = {
                "name": data["name"],
                "slug": unique_slug(model, slugify(data.get("slug") or data["name"])),
            }
            if kind == "categories":
                fields["description"] = data.get("description") or ""
            item = model.create(**fields)
            log_activity(me(request).id, f"{kind[:-1]}.create", kind[:-1], item.id, item.name)
            return success(
                {kind[:-1].replace("categorie", "category"): serializer(item)}, status=201
            )

        @app.put(f"/api/admin/{kind}/{{id:int}}", middleware=editor_up, name=f"admin.{kind}.update")
        async def update_item(request: Request, id: int) -> JSONResponse:
            item = model.find(id)
            if item is None:
                return failure(404, "Not found")
            data, error = await validated(request, schema)
            if error is not None:
                return error
            item.name = data["name"]
            item.slug = unique_slug(model, slugify(data.get("slug") or data["name"]), exclude_id=id)
            if kind == "categories":
                item.description = data.get("description") or ""
            item.save()
            log_activity(me(request).id, f"{kind[:-1]}.update", kind[:-1], item.id, item.name)
            return success({kind[:-1].replace("categorie", "category"): serializer(item)})

        @app.delete(
            f"/api/admin/{kind}/{{id:int}}", middleware=editor_up, name=f"admin.{kind}.delete"
        )
        async def delete_item(request: Request, id: int) -> JSONResponse:
            item = model.find(id)
            if item is None:
                return failure(404, "Not found")
            name = item.name
            if kind == "categories":
                for post in Post.query().where("category_id", id).get():
                    post.category_id = None
                    post.save()
            else:
                PostTag.query().where("tag_id", id).delete()
            item.delete()
            log_activity(me(request).id, f"{kind[:-1]}.delete", kind[:-1], id, name)
            return success({"id": id, "deleted": True})

    taxonomy_routes("categories", Category, CATEGORY_SCHEMA, category_dict)
    taxonomy_routes("tags", Tag, TAG_SCHEMA, tag_dict)

    # -- media -------------------------------------------------------------
    @app.get("/api/admin/media", middleware=author_up)
    async def admin_media_list(request: Request) -> JSONResponse:
        page, per_page = pagination(request, 30)
        result = Media.query().order_by("id", "desc").paginate(page, per_page)
        return success(
            {"media": [media_dict(m) for m in result["data"]], "pagination": page_meta(result)}
        )

    @app.post("/api/admin/media", middleware=author_up)
    async def admin_media_upload(request: Request) -> JSONResponse:
        try:
            form = await request.form_data(max_file_size=MAX_UPLOAD_BYTES)
        except Exception as exc:
            return failure(
                413,
                f"Upload too large (max {MAX_UPLOAD_BYTES // 1024 // 1024} MB)"
                if "too large" in str(exc).lower()
                else "Invalid upload",
            )
        upload = form.get_file("file")
        if upload is None:
            return failure(422, "Validation failed", {"file": ["A file is required"]})
        original = Path(upload.filename or "upload").name  # strip any path
        ext = Path(original).suffix.lower()
        if ext not in ALLOWED_UPLOADS:
            return failure(
                422, "Validation failed", {"file": [f"File type {ext or '(none)'} is not allowed"]}
            )
        content = upload.content
        if len(content) > MAX_UPLOAD_BYTES:
            return failure(413, "Upload too large")
        magic = _MAGIC.get(ext)
        if magic and not content.startswith(magic):
            return failure(
                422, "Validation failed", {"file": ["File content does not match its extension"]}
            )
        if ext == ".webp" and not (content[:4] == b"RIFF" and content[8:12] == b"WEBP"):
            return failure(
                422, "Validation failed", {"file": ["File content does not match its extension"]}
            )
        if ext == ".svg" and b"<svg" not in content[:2048].lower():
            return failure(
                422, "Validation failed", {"file": ["File content does not match its extension"]}
            )
        # Server-generated name: no user input reaches the filesystem path.
        filename = f"{slugify(Path(original).stem, fallback='file')}-{secrets.token_hex(6)}{ext}"
        (media_root / filename).write_bytes(content)
        media = Media(
            filename=filename,
            original_name=original,
            content_type=ALLOWED_UPLOADS[ext],
            size=len(content),
            alt_text=(form.fields.get("alt_text") or "")[:240],
        )
        media.uploader_id = me(request).id
        media.save()
        log_activity(me(request).id, "media.upload", "media", media.id, original)
        return success({"media": media_dict(media)}, status=201)

    @app.delete("/api/admin/media/{id:int}", middleware=editor_up)
    async def admin_media_delete(request: Request, id: int) -> JSONResponse:
        media = Media.find(id)
        if media is None:
            return failure(404, "Media not found")
        target = (media_root / Path(media.filename).name).resolve()
        if media_root.resolve() in target.parents and target.is_file():
            target.unlink()
        name = media.original_name
        media.delete()
        log_activity(me(request).id, "media.delete", "media", id, name or "")
        return success({"id": id, "deleted": True})

    @app.get("/media/{filename}")
    async def serve_media(request: Request, filename: str) -> Response:
        safe = Path(filename).name
        media = Media.query().where("filename", safe).first()
        target = (media_root / safe).resolve()
        if media is None or media_root.resolve() not in target.parents or not target.is_file():
            return failure(404, "Not Found")
        headers = {
            "content-type": media.content_type,
            "cache-control": "public, max-age=86400",
            "x-content-type-options": "nosniff",
        }
        if media.content_type == "image/svg+xml":
            # Neutralize any script inside uploaded SVGs.
            headers["content-security-policy"] = "default-src 'none'; sandbox"
        return Response(target.read_bytes(), headers=headers)

    # -- comments moderation ----------------------------------------------
    @app.get("/api/admin/comments", middleware=editor_up)
    async def admin_comments(request: Request) -> JSONResponse:
        query = Comment.query()
        status = request.query_params.get("status")
        if status:
            if status not in COMMENT_STATUSES:
                return failure(422, "Validation failed", {"status": ["Invalid status"]})
            query = query.where("status", status)
        page, per_page = pagination(request, 30)
        result = query.order_by("id", "desc").paginate(page, per_page)
        return success(
            {"comments": [comment_dict(c) for c in result["data"]], "pagination": page_meta(result)}
        )

    @app.post("/api/admin/comments/{id:int}/{action}", middleware=editor_up)
    async def admin_comment_action(request: Request, id: int, action: str) -> JSONResponse:
        mapping = {
            "approve": "approved",
            "reject": "rejected",
            "spam": "spam",
            "pending": "pending",
        }
        if action not in mapping:
            return failure(404, "Unknown action")
        comment = Comment.find(id)
        if comment is None:
            return failure(404, "Comment not found")
        comment.status = mapping[action]
        comment.save()
        log_activity(me(request).id, f"comment.{action}", "comment", id, comment.author_name)
        return success({"comment": comment_dict(comment)})

    @app.delete("/api/admin/comments/{id:int}", middleware=editor_up)
    async def admin_comment_delete(request: Request, id: int) -> JSONResponse:
        comment = Comment.find(id)
        if comment is None:
            return failure(404, "Comment not found")
        comment.delete()
        log_activity(me(request).id, "comment.delete", "comment", id, "")
        return success({"id": id, "deleted": True})

    # -- users ---------------------------------------------------------------
    @app.get("/api/admin/users", middleware=admin_only)
    async def admin_users(request: Request) -> JSONResponse:
        page, per_page = pagination(request, 30)
        result = User.query().order_by("id").paginate(page, per_page)
        return success(
            {"users": [user_dict(u) for u in result["data"]], "pagination": page_meta(result)}
        )

    @app.put("/api/admin/users/{id:int}/role", middleware=admin_only)
    async def admin_user_role(request: Request, id: int) -> JSONResponse:
        target = User.find(id)
        if target is None:
            return failure(404, "User not found")
        data, error = await validated(request, Schema({"role": String(choices=list(ROLES))}))
        if error is not None:
            return error
        if target.id == me(request).id and data["role"] != "admin":
            return failure(422, "You cannot demote yourself")
        for role in target.role_names():
            target.remove_role(role)
        target.assign_role(data["role"])
        log_activity(me(request).id, "user.role", "user", id, f"{target.email} -> {data['role']}")
        return success({"user": user_dict(target)})

    @app.post("/api/admin/users/{id:int}/deactivate", middleware=admin_only)
    async def admin_user_deactivate(request: Request, id: int) -> JSONResponse:
        target = User.find(id)
        if target is None:
            return failure(404, "User not found")
        if target.id == me(request).id:
            return failure(422, "You cannot deactivate yourself")
        target.is_active = False
        target.save()
        log_activity(me(request).id, "user.deactivate", "user", id, target.email)
        return success({"user": user_dict(target)})

    @app.post("/api/admin/users/{id:int}/activate", middleware=admin_only)
    async def admin_user_activate(request: Request, id: int) -> JSONResponse:
        target = User.find(id)
        if target is None:
            return failure(404, "User not found")
        target.is_active = True
        target.save()
        log_activity(me(request).id, "user.activate", "user", id, target.email)
        return success({"user": user_dict(target)})

    # -- settings, menus, activity -------------------------------------------
    @app.get("/api/admin/settings", middleware=admin_only)
    async def admin_settings_get(request: Request) -> JSONResponse:
        settings = get_settings()
        return success(
            {
                "settings": {
                    "site_title": settings["site_title"],
                    "site_tagline": settings["site_tagline"],
                    "posts_per_page": int(settings["posts_per_page"] or 10),
                    "comments_enabled": settings["comments_enabled"] == "1",
                    "registration_enabled": settings["registration_enabled"] == "1",
                }
            }
        )

    @app.put("/api/admin/settings", middleware=admin_only)
    async def admin_settings_put(request: Request) -> JSONResponse:
        data, error = await validated(request, SETTINGS_SCHEMA)
        if error is not None:
            return error
        for key, value in data.items():
            if isinstance(value, bool):
                set_setting(key, "1" if value else "0")
            else:
                set_setting(key, str(value))
        log_activity(me(request).id, "settings.update", "site", None, ", ".join(sorted(data)))
        return await admin_settings_get(request)

    @app.get("/api/admin/menus", middleware=editor_up)
    async def admin_menus(request: Request) -> JSONResponse:
        items = MenuItem.query().order_by("location").order_by("sort_order").get()
        return success(
            {
                "menus": [
                    {
                        "id": i.id,
                        "label": i.label,
                        "url": i.url,
                        "location": i.location,
                        "sort_order": i.sort_order,
                    }
                    for i in items
                ]
            }
        )

    @app.post("/api/admin/menus", middleware=editor_up)
    async def admin_menu_create(request: Request) -> JSONResponse:
        data, error = await validated(request, MENU_SCHEMA)
        if error is not None:
            return error
        if not re.match(r"^(https?://|/|#)", data["url"]):
            return failure(
                422, "Validation failed", {"url": ["URL must start with http(s)://, / or #"]}
            )
        item = MenuItem.create(**data)
        log_activity(me(request).id, "menu.create", "menu", item.id, item.label)
        return success(
            {
                "menu": {
                    "id": item.id,
                    "label": item.label,
                    "url": item.url,
                    "location": item.location,
                    "sort_order": item.sort_order,
                }
            },
            status=201,
        )

    @app.put("/api/admin/menus/{id:int}", middleware=editor_up)
    async def admin_menu_update(request: Request, id: int) -> JSONResponse:
        item = MenuItem.find(id)
        if item is None:
            return failure(404, "Menu item not found")
        data, error = await validated(request, MENU_SCHEMA)
        if error is not None:
            return error
        if not re.match(r"^(https?://|/|#)", data["url"]):
            return failure(
                422, "Validation failed", {"url": ["URL must start with http(s)://, / or #"]}
            )
        item.fill(**data)
        item.save()
        log_activity(me(request).id, "menu.update", "menu", item.id, item.label)
        return success(
            {
                "menu": {
                    "id": item.id,
                    "label": item.label,
                    "url": item.url,
                    "location": item.location,
                    "sort_order": item.sort_order,
                }
            }
        )

    @app.delete("/api/admin/menus/{id:int}", middleware=editor_up)
    async def admin_menu_delete(request: Request, id: int) -> JSONResponse:
        item = MenuItem.find(id)
        if item is None:
            return failure(404, "Menu item not found")
        label = item.label
        item.delete()
        log_activity(me(request).id, "menu.delete", "menu", id, label)
        return success({"id": id, "deleted": True})

    @app.get("/api/admin/activity", middleware=editor_up)
    async def admin_activity(request: Request) -> JSONResponse:
        page, per_page = pagination(request, 30)
        result = ActivityLog.query().order_by("id", "desc").paginate(page, per_page)
        rows = []
        for a in result["data"]:
            actor = User.find(a.user_id) if a.user_id else None
            rows.append(
                {
                    "id": a.id,
                    "action": a.action,
                    "subject_type": a.subject_type,
                    "subject_id": a.subject_id,
                    "detail": a.detail or "",
                    "actor": actor.name if actor else None,
                    "created_at": _iso(a.created_at),
                }
            )
        return success({"activity": rows, "pagination": page_meta(result)})

    # ------------------------------------------------------------- static
    views = ViewEngine(Path(views_dir) if views_dir is not None else VIEWS_DIR)
    app.set_views(views)
    public_root = Path(public_dir or frontend_dir) if (public_dir or frontend_dir) else PUBLIC_DIR
    sdk_root = Path(sdk_dir) if sdk_dir is not None else JS_SDK_DIR

    def serve_file(root: Path, rel: str) -> Response:
        root = root.resolve()
        candidate = (root / rel.lstrip("/")).resolve()
        if (candidate != root and root not in candidate.parents) or not candidate.is_file():
            return failure(404, "Not Found")
        media_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
        if candidate.suffix == ".js":
            media_type = "text/javascript; charset=utf-8"
        elif candidate.suffix == ".css":
            media_type = "text/css; charset=utf-8"
        elif candidate.suffix == ".html":
            media_type = "text/html; charset=utf-8"
        return Response(
            candidate.read_bytes(),
            headers={"content-type": media_type, "cache-control": "no-cache"},
        )

    def admin_shell(request: Request) -> Response:
        return views.render_response(
            "admin", request=request, headers={"cache-control": "no-cache"}
        )

    @app.get("/admin")
    async def admin_index(request: Request) -> Response:
        return admin_shell(request)

    @app.get("/admin/{path:path}")
    async def admin_static(request: Request, path: str) -> Response:
        if "." not in Path(path).name or path == "index.html":  # SPA route -> shell
            return admin_shell(request)
        # Historical asset URLs map into public/css|js; anything else is
        # served from public/ as-is (traversal-checked by serve_file),
        # which also keeps a flat old-frontend_dir layout working.
        asset = {"styles.css": "css/styles.css", "main.js": "js/main.js"}.get(path)
        if asset is not None:
            response = serve_file(public_root, asset)
            if response.status_code != 404:
                return response
        return serve_file(public_root, path)

    @app.get("/sdk/{path:path}")
    async def serve_sdk(request: Request, path: str) -> Response:
        return serve_file(sdk_root, path)

    @app.get("/{path:path}")
    async def catch_all(request: Request, path: str) -> Response:
        if path.startswith("api/"):
            return failure(404, "Not Found")
        return not_found_page()

    app.state["db"] = db
    app.state["auth"] = auth
    app.state["media_dir"] = media_root
    app.state["views"] = views
    return app
