# Spanstack Tasks — controller (MVC): a full-stack CRUD app built with
# Spanstack itself.
#
# spanstack-core Application + spanstack-auth (register / login /
# refresh rotation / logout, scrypt password hashing, JWT access tokens) +
# the Task model (app/models/task.py, spanstack-orm on spanstack-database,
# SQLite, persistent) + spanstack-validation schemas + spanstack-http
# middleware (CORS, security headers, rate limiting). The page shell is a
# .spans view (app/views/home.spans in app/views/layouts/app.spans,
# rendered by spanstack-mvc ViewEngine at /); its CSS/JS live in public/
# and are served at /styles.css and /main.js, and the real
# @spanstack/client + @spanstack/auth SDK sources at /sdk — no build step.
#
# Run from the repository root:
#   uv run spanstack dev --app examples/spanstack-crud-app/routes.py:app
# then open http://127.0.0.1:8000/
#
# Environment:
#   DATABASE_URL           default: sqlite file in the example root
#   SPANSTACK_AUTH_SECRET  default: ephemeral development secret (warning);
#                          set it so tokens survive restarts
#   SPANSTACK_ENV          default "development" for this example
#   SPANSTACK_SEED_DEMO    "1" seeds a local-demo user + sample tasks
#                          (demo@spanstack.local / demo-password-123)
from __future__ import annotations

import mimetypes
import os
from datetime import date, datetime
from pathlib import Path
from typing import Any

from spanstack_auth import AuthConfig, User, current_user, hash_password, mount_auth
from spanstack_core import Application
from spanstack_database import Database
from spanstack_http import (
    CORSMiddleware,
    JSONResponse,
    RateLimitMiddleware,
    Request,
    Response,
    SecurityHeadersMiddleware,
)
from spanstack_mvc import ViewEngine
from spanstack_orm import Model
from spanstack_validation import Date, Schema, String, ValidationError

from ..models import PRIORITIES, STATUSES, Task

EXAMPLE_DIR = Path(__file__).resolve().parents[2]
VIEWS_DIR = EXAMPLE_DIR / "app" / "views"
PUBLIC_DIR = EXAMPLE_DIR / "public"
# Back-compat alias: frontend_dir= now points at the public-assets
# directory (public/, holding css/ and js/) instead of frontend/.
FRONTEND_DIR = PUBLIC_DIR
# In the repo the SDK lives in packages/; in the standalone zip it is
# vendored next to the app as sdk/. Either layout works.
_REPO_SDK = EXAMPLE_DIR.parents[1] / "packages" / "spanstack-frontend" / "js"
JS_SDK_DIR = _REPO_SDK if _REPO_SDK.is_dir() else EXAMPLE_DIR / "sdk"

SORTS = {
    "created_desc": ("created_at", "desc"),
    "created_asc": ("created_at", "asc"),
    "due_asc": ("due_date", "asc"),
    "due_desc": ("due_date", "desc"),
    "title_asc": ("title", "asc"),
    "priority_desc": ("priority_rank", "desc"),
}
_PRIORITY_RANK = {"low": 1, "medium": 2, "high": 3}

# Server-side validation for task payloads (spanstack-validation).
# Unknown keys are ignored, so a client can never mass-assign owner_id/id.
TASK_SCHEMA = Schema(
    {
        "title": String(min_length=1, max_length=120),
        "description": String(required=False, max_length=2000, default=""),
        "status": String(required=False, choices=list(STATUSES), default="todo"),
        "priority": String(required=False, choices=list(PRIORITIES), default="medium"),
        "due_date": Date(required=False, allow_none=True, default=None),
    }
)
# Partial updates: every field optional, at least the sent ones validated.
TASK_PATCH_SCHEMA = Schema(
    {
        "title": String(required=False, min_length=1, max_length=120),
        "description": String(required=False, max_length=2000),
        "status": String(required=False, choices=list(STATUSES)),
        "priority": String(required=False, choices=list(PRIORITIES)),
        "due_date": Date(required=False, allow_none=True),
    }
)


def success(data: Any, status: int = 200) -> JSONResponse:
    return JSONResponse({"success": True, "data": data}, status_code=status)


def failure(status: int, message: str, errors: dict[str, list[str]] | None = None) -> JSONResponse:
    body: dict[str, Any] = {"success": False, "error": {"status": status, "message": message}}
    if errors is not None:
        body["errors"] = errors
    return JSONResponse(body, status_code=status)


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def serialize_task(task: Task) -> dict[str, Any]:
    return {
        "id": task.id,
        "title": task.title,
        "description": task.description or "",
        "status": task.status,
        "priority": task.priority,
        "due_date": _iso(task.due_date),
        "created_at": _iso(task.created_at),
        "updated_at": _iso(task.updated_at),
    }


def _like_pattern(term: str) -> str:
    """Escape LIKE wildcards so search text always matches literally."""
    escaped = term.replace("!", "!!").replace("%", "!%").replace("_", "!_")
    return f"%{escaped}%"


def _seed_demo() -> None:
    """Optional local-demo account (SPANSTACK_SEED_DEMO=1 only).

    The password is documented in the README and is for local demo use
    only; it is stored hashed (scrypt via spanstack-auth) like any user.
    """
    email = "demo@spanstack.local"
    if User.query().where("email", email).first() is not None:
        return
    user = User.create(
        name="Demo User",
        email=email,
        password_hash=hash_password("demo-password-123"),
    )
    samples = [
        ("Welcome to Spanstack Tasks", "Edit me, complete me, or delete me.", "todo", "high"),
        (
            "Try search and filters",
            "Search matches title and description.",
            "in_progress",
            "medium",
        ),
        ("Ship something", "Build Anything. Connect Everything.", "done", "low"),
    ]
    for title, description, status, priority in samples:
        task = Task(
            title=title,
            description=description,
            status=status,
            priority=priority,
            priority_rank=_PRIORITY_RANK[priority],
        )
        task.owner_id = user.id
        task.save()


def create_app(
    database_url: str | None = None,
    *,
    secret: str | None = None,
    env: str | None = None,
    frontend_dir: Path | None = None,
    public_dir: Path | None = None,
    views_dir: Path | None = None,
    sdk_dir: Path | None = None,
    seed_demo: bool | None = None,
) -> Application:
    """Build the application (factory so tests can use a throwaway DB).

    ``public_dir`` overrides the public/ assets directory;
    ``frontend_dir`` is kept as a deprecated alias for it (the old
    frontend/ directory; flat styles.css/main.js layouts still work).
    ``views_dir`` overrides app/views/ (.spans page shell).
    """
    env = env or os.environ.get("SPANSTACK_ENV", "development")
    database_url = database_url or os.environ.get(
        "DATABASE_URL", f"sqlite:///{EXAMPLE_DIR / 'tasks.sqlite3'}"
    )
    db = Database(database_url)
    Model.set_database(db)
    Task.set_database(db)

    app = Application("spanstack-crud-app", env=env)
    # Bearer-token API: no cookies are used for auth, so CSRF does not
    # apply; CORS is same-origin friendly and security headers are on.
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(CORSMiddleware, allow_origins=["*"])
    # Global safety net; spanstack-auth additionally rate-limits login
    # attempts per account/IP (AuthConfig.login_rate_limit).
    app.add_middleware(RateLimitMiddleware, limit=600, window=60)

    auth = mount_auth(
        app,
        db,
        config=AuthConfig(
            secret=secret if secret is not None else os.environ.get("SPANSTACK_AUTH_SECRET"),
            env=env,
            send_verification_email=False,
        ),
    )
    require_auth = [auth.require_auth()]
    Task.create_table()
    if seed_demo is None:
        seed_demo = os.environ.get("SPANSTACK_SEED_DEMO") == "1"
    if seed_demo:
        _seed_demo()

    def owner_id(request: Request) -> int | None:
        user = current_user(request)
        return getattr(user, "id", None) if user is not None else None

    def own_task(request: Request, task_id: int) -> Task | None:
        return Task.query().where("id", task_id).where("owner_id", owner_id(request)).first()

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

    @app.get("/api/health")
    async def health() -> JSONResponse:
        return success({"status": "ok", "app": "spanstack-crud-app"})

    @app.get("/api/tasks", middleware=require_auth)
    async def list_tasks(request: Request) -> JSONResponse:
        params = request.query_params
        errors: dict[str, list[str]] = {}
        status = params.get("status") or None
        priority = params.get("priority") or None
        sort = params.get("sort") or "created_desc"
        if status is not None and status not in STATUSES:
            errors["status"] = [f"status must be one of: {', '.join(STATUSES)}"]
        if priority is not None and priority not in PRIORITIES:
            errors["priority"] = [f"priority must be one of: {', '.join(PRIORITIES)}"]
        if sort not in SORTS:
            errors["sort"] = [f"sort must be one of: {', '.join(SORTS)}"]
        try:
            page = max(1, int(params.get("page") or 1))
            per_page = min(100, max(1, int(params.get("per_page") or 10)))
        except ValueError:
            page, per_page = 1, 10
            errors["page"] = ["page and per_page must be integers"]
        if errors:
            return failure(422, "Validation failed", errors)

        query = Task.query().where("owner_id", owner_id(request))
        if status:
            query = query.where("status", status)
        if priority:
            query = query.where("priority", priority)
        search = (params.get("search") or "").strip()
        if search:
            pattern = _like_pattern(search)
            query = query.where_group(
                lambda q: q.where_like("title", pattern, escape="!").or_where_like(
                    "description", pattern, escape="!"
                )
            )
        column, direction = SORTS[sort]
        result = query.order_by(column, direction).order_by("id", "desc").paginate(page, per_page)
        return success(
            {
                "tasks": [serialize_task(task) for task in result["data"]],
                "pagination": {
                    "total": result["total"],
                    "page": result["page"],
                    "per_page": result["per_page"],
                    "pages": result["pages"],
                    "has_next": result["has_next"],
                    "has_previous": result["has_previous"],
                },
            }
        )

    @app.post("/api/tasks", middleware=require_auth)
    async def create_task(request: Request) -> JSONResponse:
        data, error = await validated(request, TASK_SCHEMA)
        if error is not None:
            return error
        task = Task(**data, priority_rank=_PRIORITY_RANK[data["priority"]])
        task.owner_id = owner_id(request)
        task.save()
        return success({"task": serialize_task(task)}, status=201)

    @app.get("/api/tasks/{id:int}", middleware=require_auth)
    async def show_task(request: Request, id: int) -> JSONResponse:
        task = own_task(request, id)
        if task is None:
            return failure(404, "Task not found")
        return success({"task": serialize_task(task)})

    @app.put("/api/tasks/{id:int}", middleware=require_auth)
    async def update_task(request: Request, id: int) -> JSONResponse:
        task = own_task(request, id)
        if task is None:
            return failure(404, "Task not found")
        data, error = await validated(request, TASK_SCHEMA)
        if error is not None:
            return error
        task.fill(**data, priority_rank=_PRIORITY_RANK[data["priority"]])
        task.save()
        return success({"task": serialize_task(task)})

    @app.patch("/api/tasks/{id:int}", middleware=require_auth)
    async def patch_task(request: Request, id: int) -> JSONResponse:
        task = own_task(request, id)
        if task is None:
            return failure(404, "Task not found")
        data, error = await validated(request, TASK_PATCH_SCHEMA)
        if error is not None:
            return error
        if "priority" in data:
            data["priority_rank"] = _PRIORITY_RANK[data["priority"]]
        if data:
            task.fill(**data)
            task.save()
        return success({"task": serialize_task(task)})

    @app.post("/api/tasks/{id:int}/toggle", middleware=require_auth)
    async def toggle_task(request: Request, id: int) -> JSONResponse:
        task = own_task(request, id)
        if task is None:
            return failure(404, "Task not found")
        task.status = "todo" if task.status == "done" else "done"
        task.save()
        return success({"task": serialize_task(task)})

    @app.delete("/api/tasks/{id:int}", middleware=require_auth)
    async def delete_task(request: Request, id: int) -> JSONResponse:
        task = own_task(request, id)
        if task is None:
            return failure(404, "Task not found")
        task.delete()
        return success({"id": id, "deleted": True})

    # --- views + static: .spans shell, public assets, SDK (last) --------
    views = ViewEngine(Path(views_dir) if views_dir is not None else VIEWS_DIR)
    app.set_views(views)
    public_root = Path(public_dir or frontend_dir) if (public_dir or frontend_dir) else PUBLIC_DIR
    sdk_root = Path(sdk_dir) if sdk_dir is not None else JS_SDK_DIR

    def serve_public_asset(filename: str, *rel_parts: str) -> Response:
        """Serve one public/ asset at its historical URL.

        Looks under public/css|js first, then flat in the given directory
        (old frontend_dir layout). Traversal outside the root is a 404.
        """
        root = public_root.resolve()
        for rel in (Path(*rel_parts), Path(filename)):
            candidate = (root / rel).resolve()
            if root in candidate.parents and candidate.is_file():
                media_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
                if candidate.suffix == ".js":
                    media_type = "text/javascript; charset=utf-8"
                elif candidate.suffix == ".css":
                    media_type = "text/css; charset=utf-8"
                return Response(
                    candidate.read_bytes(),
                    headers={"content-type": media_type, "cache-control": "public, max-age=3600"},
                )
        return failure(404, "Not Found")

    def home_shell(request: Request) -> Response:
        return views.render_response("home", request=request, headers={"cache-control": "no-cache"})

    @app.route("/", methods=("GET", "HEAD"))
    async def home(request: Request) -> Response:
        return home_shell(request)

    @app.route("/index.html", methods=("GET", "HEAD"))
    async def index_html(request: Request) -> Response:
        return home_shell(request)

    @app.route("/styles.css", methods=("GET", "HEAD"))
    async def styles() -> Response:
        return serve_public_asset("styles.css", "css", "styles.css")

    @app.route("/main.js", methods=("GET", "HEAD"))
    async def main_js() -> Response:
        return serve_public_asset("main.js", "js", "main.js")

    @app.get("/sdk/{path:path}")
    async def serve_sdk(path: str) -> Response:
        root = sdk_root.resolve()
        candidate = (root / path.lstrip("/")).resolve()
        if (candidate != root and root not in candidate.parents) or not candidate.is_file():
            return failure(404, "Not Found")
        media_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
        if candidate.suffix == ".js":
            media_type = "text/javascript; charset=utf-8"
        return Response(
            candidate.read_bytes(),
            headers={"content-type": media_type, "cache-control": "no-cache"},
        )

    @app.route("/{path:path}", methods=("GET", "HEAD"))
    async def spa_fallback(request: Request, path: str) -> Response:
        # Same semantics mount_frontend had: unknown extensionless paths
        # get the shell (client-side routing), /api/* and dotted paths 404.
        if path == "api" or path.startswith("api/"):
            return failure(404, "Not Found")
        if "." not in Path(path).name:
            return home_shell(request)
        return failure(404, "Not Found")

    app.state["db"] = db
    app.state["auth"] = auth
    app.state["views"] = views
    return app
