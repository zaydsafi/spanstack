# Spanstack blog example (Milestone 3): controllers + validation + templates
# + middleware, persisted to SQLite through the ORM (Author / Post /
# Comment relationships, migrations + seeding on first run).
#
# Run:  spanstack dev --app examples/blog/main.py:app
# HTML:  http://127.0.0.1:8000/            JSON API: /api/posts
# Database: DATABASE_URL env, else examples/blog/blog.sqlite3
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from spanstack_core import Application
from spanstack_database import Database, Migrator
from spanstack_http import (
    CORSMiddleware,
    CSRFMiddleware,
    RedirectResponse,
    Request,
    RequestLoggingMiddleware,
    SecurityHeadersMiddleware,
    SessionMiddleware,
)
from spanstack_orm import (
    BelongsTo,
    HasMany,
    IntegerField,
    Model,
    StringField,
    TextField,
    model_binder,
)
from spanstack_routing import ApiController
from spanstack_validation import Schema, String, validate_request

BASE_DIR = Path(__file__).parent
TEMPLATES_DIR = BASE_DIR / "templates"
MIGRATIONS_DIR = BASE_DIR / "migrations"

post_schema = Schema(
    {
        "title": String(required=True, min_length=3, max_length=120),
        "body": String(required=True, min_length=10),
        "author": String(required=False, max_length=60, default="anonymous"),
    }
)
comment_schema = Schema(
    {
        "body": String(required=True, min_length=2, max_length=500),
        "author": String(required=False, max_length=60, default="anonymous"),
    }
)


class Author(Model):
    table = "authors"
    fillable = ["name"]

    id = IntegerField(primary_key=True, auto_increment=True)
    name = StringField(max_length=60, unique=True)
    posts = HasMany("Post", foreign_key="author_id")
    comments = HasMany("Comment", foreign_key="author_id")


class Post(Model):
    table = "posts"
    fillable = ["title", "body", "author_id"]

    id = IntegerField(primary_key=True, auto_increment=True)
    title = StringField(max_length=120)
    body = TextField()
    author_id = IntegerField(nullable=True)
    author = BelongsTo(Author, foreign_key="author_id")
    comments = HasMany("Comment", foreign_key="post_id")


class Comment(Model):
    table = "comments"
    fillable = ["body", "post_id", "author_id"]

    id = IntegerField(primary_key=True, auto_increment=True)
    body = TextField()
    post_id = IntegerField()
    author_id = IntegerField(nullable=True)
    post = BelongsTo(Post, foreign_key="post_id")
    author = BelongsTo(Author, foreign_key="author_id")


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


def serialize_post(post: Post, *, with_comments: bool = False) -> dict[str, Any]:
    author = post.author
    data: dict[str, Any] = {
        "id": post.id,
        "title": post.title,
        "body": post.body,
        "author": author.name if author is not None else "anonymous",
        "author_id": post.author_id,
        "created_at": post.created_at.isoformat() if post.created_at else None,
        "updated_at": post.updated_at.isoformat() if post.updated_at else None,
    }
    if with_comments:
        data["comments"] = [serialize_comment(c) for c in post.comments.all()]
    return data


def serialize_comment(comment: Comment) -> dict[str, Any]:
    author = comment.author
    return {
        "id": comment.id,
        "post_id": comment.post_id,
        "body": comment.body,
        "author": author.name if author is not None else "anonymous",
        "created_at": comment.created_at.isoformat() if comment.created_at else None,
    }


def _author_for(name: str) -> Author:
    return Author.first_or_create({"name": name or "anonymous"})


class PostController(ApiController):
    """JSON API resource controller for /api/posts (ORM-backed)."""

    async def index(self):
        posts = Post.query().with_("author").order_by("id").get()
        return self.paginate([serialize_post(p) for p in posts])

    async def show(self, id: int):
        post = Post.find(id)
        if post is None:
            return self.error("Post not found", status_code=404)
        return self.success(serialize_post(post, with_comments=True))

    async def store(self):
        data = await validate_request(self.request, post_schema)
        author = _author_for(data.pop("author", "anonymous"))
        post = Post.create(author_id=author.id, **data)
        return self.created(serialize_post(post))

    async def update(self, id: int):
        post = Post.find(id)
        if post is None:
            return self.error("Post not found", status_code=404)
        data = await validate_request(self.request, post_schema)
        author = _author_for(data.pop("author", "anonymous"))
        post.fill(author_id=author.id, **data)
        post.save()
        return self.success(serialize_post(post))

    async def destroy(self, id: int):
        post = Post.find(id)
        if post is None:
            return self.error("Post not found", status_code=404)
        post.delete()
        return self.success({"id": id, "deleted": True})


app = Application("blog", templates_dir=TEMPLATES_DIR)
app.add_middleware(RequestLoggingMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(CORSMiddleware, allow_origins=["*"])
app.add_middleware(
    SessionMiddleware, secret=os.environ.get("SPANSTACK_SECRET_KEY", "blog-dev-secret-change-me")
)
app.add_middleware(CSRFMiddleware, exempt_paths=["/api/*"])
app.resource("/api/posts", PostController, name="api.posts")


@app.get("/api/posts/{id:int}/comments", name="api.post-comments")
async def list_comments(id: int):
    post = Post.find(id)
    if post is None:
        return {"success": False, "error": {"status": 404, "message": "Post not found"}}
    return {"success": True, "data": [serialize_comment(c) for c in post.comments.all()]}


@app.post("/api/posts/{id:int}/comments", name="api.post-comments-create")
async def create_comment(request: Request, id: int):
    post = Post.find(id)
    if post is None:
        return {"success": False, "error": {"status": 404, "message": "Post not found"}}
    data = await validate_request(request, comment_schema)
    author = _author_for(data.pop("author", "anonymous"))
    comment = post.comments.create(author_id=author.id, **data)
    return {"success": True, "data": serialize_comment(comment)}


@app.get("/", name="home")
async def home(request: Request):
    posts = Post.query().with_("author").order_by("id").get()
    return app.render_template(
        "index.html",
        {
            "posts": [serialize_post(p) for p in posts],
            "csrf_token": request.state.get("csrf_token", ""),
        },
    )


# Route-model binding: {id} resolves to a Post; missing -> 404.
@app.get("/posts/{id:int}", name="post-page", binders={"id": model_binder(Post)})
async def post_page(id: Post):
    return app.render_template("post.html", {"post": serialize_post(id, with_comments=True)})


@app.post("/posts", name="post-create")
async def create_post(request: Request):
    data = await validate_request(request, post_schema)
    author = _author_for(data.pop("author", "anonymous"))
    post = Post.create(author_id=author.id, **data)
    return RedirectResponse(f"/posts/{post.id}", status_code=303)


@app.get("/health", name="health")
async def health():
    return {"status": "ok", "database": "ok" if db.ping() else "down"}
