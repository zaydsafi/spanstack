# Spanstack blog example: full MVC (models + .spans views + controllers),
# persisted to SQLite through the ORM (Author / Post / Comment
# relationships, migrations + seeding on first run).
#
# Run:  spanstack dev --app examples/blog/main.py:app
# HTML:  http://127.0.0.1:8000/            JSON API: /api/posts
# Database: DATABASE_URL env, else examples/blog/blog.sqlite3
from __future__ import annotations

import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

# The example package is named ``app`` (MVC convention); if another
# project's ``app`` package is already imported (e.g. in the full
# test suite), evict it so ``app.models`` resolves to this blog.
_existing_app = sys.modules.get("app")
if _existing_app is not None:
    _paths = [Path(p) for p in getattr(_existing_app, "__path__", [])]
    if BASE_DIR / "app" not in _paths:
        for _name in [n for n in sys.modules if n == "app" or n.startswith("app.")]:
            del sys.modules[_name]

from app.models import Author  # noqa: E402
from app.routes import register  # noqa: E402
from spanstack_core import Application  # noqa: E402
from spanstack_database import Database, Migrator  # noqa: E402
from spanstack_http import (  # noqa: E402
    CORSMiddleware,
    CSRFMiddleware,
    RequestLoggingMiddleware,
    SecurityHeadersMiddleware,
    SessionMiddleware,
)
from spanstack_mvc import Model, ViewEngine  # noqa: E402

VIEWS_DIR = BASE_DIR / "app" / "views"
MIGRATIONS_DIR = BASE_DIR / "migrations"


def database_url() -> str:
    return os.environ.get("DATABASE_URL", f"sqlite:///{BASE_DIR / 'blog.sqlite3'}")


db = Database(database_url())
Model.set_database(db)


def ensure_database() -> None:
    """Run migrations and seed the starter posts on first run."""
    Migrator(db, MIGRATIONS_DIR).migrate()
    if Author.query().count() == 0:
        spanstack = Author.create(name="spanstack")
        welcome = spanstack.posts.create(
            title="Welcome to Spanstack",
            body="Build Anything. Connect Everything. This blog runs on "
            "the Milestone 3 database ecosystem.",
        )
        spanstack.posts.create(
            title="Controllers, validation, templates",
            body="Resource controllers, schema validation and an "
            "autoescaping template engine, all standard-library-first.",
        )
        welcome.comments.create(
            body="First comment — stored through the ORM.",
            author_id=spanstack.id,
        )


ensure_database()

views = ViewEngine(VIEWS_DIR)
app = Application("blog")
app.add_middleware(RequestLoggingMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(CORSMiddleware, allow_origins=["*"])
app.add_middleware(
    SessionMiddleware, secret=os.environ.get("SPANSTACK_SECRET_KEY", "blog-dev-secret-change-me")
)
app.add_middleware(CSRFMiddleware, exempt_paths=["/api/*"])
register(app, views, db)
