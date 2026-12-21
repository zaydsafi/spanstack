# Spanstack fullstack-vanilla example backend (Milestone 5).
#
# Zero-install end-to-end: this backend serves the vanilla frontend AND the
# JS SDK (under /sdk), so the browser imports the real @spanstack/client +
# @spanstack/auth sources with no npm install and no build step.
#
# Run from the repository root:
#   uv run spanstack dev --app examples/fullstack-vanilla/backend/app.py:app
# then open http://127.0.0.1:8000/
#
# Environment:
#   DATABASE_URL        default sqlite file next to this module
#   SPANSTACK_AUTH_SECRET  default: ephemeral development secret (warning)
#   SPANSTACK_ENV          default "development" for this example
from __future__ import annotations

import asyncio
import itertools
import mimetypes
import os
from pathlib import Path
from typing import Any

from spanstack_core import Application
from spanstack_http import (
    CORSMiddleware,
    JSONResponse,
    Request,
    Response,
    SSEResponse,
    WebSocketDisconnect,
)
from spanstack_mvc import ViewEngine

BASE_DIR = Path(__file__).resolve().parent
EXAMPLE_DIR = BASE_DIR.parent
FRONTEND_DIR = EXAMPLE_DIR / "frontend"
REPO_ROOT = EXAMPLE_DIR.parents[1]
JS_SDK_DIR = REPO_ROOT / "packages" / "spanstack-frontend" / "js"

app = Application("fullstack-vanilla", env=os.environ.get("SPANSTACK_ENV", "development"))
app.add_middleware(CORSMiddleware, allow_origins=["*"])

# ---------------------------------------------------------------------------
# INTEGRATION POINT (auth): the only place this example touches spanstack-auth.
# mount_auth registers POST /api/auth/{register,login,refresh,logout,
# forgot-password,reset-password,verify-email} and GET /api/auth/me, and
# returns the AuthService whose require_auth() is route middleware.
# If the auth API ever changes, fix it here and nowhere else.
# ---------------------------------------------------------------------------
try:
    from spanstack_auth import AuthConfig, current_user, mount_auth

    _database_url = os.environ.get("DATABASE_URL", f"sqlite:///{BASE_DIR / 'vanilla.sqlite3'}")
    auth_service = mount_auth(
        app,
        _database_url,
        config=AuthConfig(
            secret=os.environ.get("SPANSTACK_AUTH_SECRET"),
            env=app.env,
            send_verification_email=False,
        ),
    )
    require_auth = [auth_service.require_auth()]
except ImportError:  # pragma: no cover - auth package missing: honest 501s
    auth_service = None
    require_auth = []

    def current_user(request: Request) -> None:  # type: ignore[no-redef]
        return None

    @app.post("/api/auth/{action}")
    async def _auth_unavailable(action: str) -> JSONResponse:
        return failure(501, "spanstack-auth is not installed in this environment")


def success(data: Any, status: int = 200) -> JSONResponse:
    return JSONResponse({"success": True, "data": data}, status_code=status)


def failure(status: int, message: str, errors: dict[str, list[str]] | None = None) -> JSONResponse:
    body: dict[str, Any] = {"success": False, "error": {"status": status, "message": message}}
    if errors is not None:
        body["errors"] = errors
    return JSONResponse(body, status_code=status)


# --- protected example API ---------------------------------------------------
# Notes are in-memory and per-user (reset on restart) to keep the example
# zero-setup; swap the dict for spanstack-orm models in a real app.
_notes: dict[int, dict[str, Any]] = {}
_note_ids = itertools.count(1)


def _owner_id(request: Request) -> int | None:
    user = current_user(request)
    return getattr(user, "id", None) if user is not None else None


def _public_note(note: dict[str, Any]) -> dict[str, Any]:
    return {key: note[key] for key in ("id", "title", "body")}


async def _note_payload(request: Request) -> tuple[dict[str, str], JSONResponse | None]:
    try:
        data = await request.json()
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    title = str(data.get("title") or "").strip()
    body = str(data.get("body") or "").strip()
    errors: dict[str, list[str]] = {}
    if not title:
        errors["title"] = ["Title is required"]
    elif len(title) > 200:
        errors["title"] = ["Title must be at most 200 characters"]
    if len(body) > 5000:
        errors["body"] = ["Body must be at most 5000 characters"]
    if errors:
        return {}, failure(422, "Validation failed", errors)
    return {"title": title, "body": body}, None


@app.get("/api/health")
async def health() -> JSONResponse:
    return success({"status": "ok", "auth": auth_service is not None})


@app.get("/api/profile", middleware=require_auth)
async def profile(request: Request) -> JSONResponse:
    user = current_user(request)
    if user is None:
        return failure(401, "Unauthenticated")
    return success({"user": user.to_public_dict()})


@app.get("/api/notes", middleware=require_auth)
async def list_notes(request: Request) -> JSONResponse:
    owner = _owner_id(request)
    notes = [_public_note(n) for n in _notes.values() if n["owner_id"] == owner]
    return success({"notes": notes})


@app.post("/api/notes", middleware=require_auth)
async def create_note(request: Request) -> JSONResponse:
    payload, error = await _note_payload(request)
    if error is not None:
        return error
    note = {"id": next(_note_ids), "owner_id": _owner_id(request), **payload}
    _notes[note["id"]] = note
    return success({"note": _public_note(note)}, status=201)


@app.put("/api/notes/{id:int}", middleware=require_auth)
async def update_note(request: Request, id: int) -> JSONResponse:
    note = _notes.get(id)
    if note is None or note["owner_id"] != _owner_id(request):
        return failure(404, "Note not found")
    payload, error = await _note_payload(request)
    if error is not None:
        return error
    note.update(payload)
    return success({"note": _public_note(note)})


@app.delete("/api/notes/{id:int}", middleware=require_auth)
async def delete_note(request: Request, id: int) -> JSONResponse:
    note = _notes.get(id)
    if note is None or note["owner_id"] != _owner_id(request):
        return failure(404, "Note not found")
    del _notes[id]
    return success({"id": id, "deleted": True})


# --- realtime demos ----------------------------------------------------------
@app.websocket("/ws")
async def websocket_echo(ws: Any) -> None:
    await ws.accept()
    await ws.send_json({"type": "welcome", "message": "Connected to Spanstack /ws echo"})
    try:
        while True:
            text = await ws.receive_text()
            await ws.send_json({"type": "echo", "message": text})
    except WebSocketDisconnect:
        return


@app.get("/api/events")
async def events(request: Request) -> SSEResponse:
    async def stream() -> Any:
        for tick in itertools.count(1):
            yield {"event": "tick", "data": {"tick": tick}}
            await asyncio.sleep(2)

    return SSEResponse(stream(), heartbeat=15)


# ---------------------------------------------------------------------------
# INTEGRATION POINT (frontend serving): /sdk exposes the JS SDK sources so
# the vanilla frontend can `import ... from '/sdk/client/src/index.js'`
# with no install. The app shell (frontend/index.spans) is rendered as a
# .spans view with SPA fallback; static assets are served as files.
# Mounted last, after the API routes.
# ---------------------------------------------------------------------------
def _serve_file(root: Path, url_path: str) -> Response:
    root = root.resolve()
    candidate = (root / url_path.lstrip("/")).resolve()
    if candidate != root and root not in candidate.parents:
        return failure(404, "Not Found")
    if candidate.is_dir():
        candidate = candidate / "index.html"
    if not candidate.is_file():
        return failure(404, "Not Found")
    media_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
    if candidate.suffix == ".js":
        media_type = "text/javascript; charset=utf-8"
    return Response(
        candidate.read_bytes(),
        headers={"content-type": media_type, "cache-control": "no-cache"},
    )


@app.get("/sdk/{path:path}")
async def serve_sdk(path: str) -> Response:
    return _serve_file(JS_SDK_DIR, path)


# The app shell is a .spans view (frontend/index.spans), rendered by
# the ViewEngine; main.js/styles.css stay static files.  (This replaces
# spanstack_frontend.mount_frontend, which serves a static index.html;
# the SPA-fallback semantics below are the same.)
views = ViewEngine(FRONTEND_DIR)
app.set_views(views)


def _render_index(request: Request) -> Response:
    return views.render_response(
        "index",
        {"title": "Spanstack — Fullstack Vanilla Example"},
        request=request,
        headers={"cache-control": "no-cache"},
    )


@app.get("/")
async def _index(request: Request) -> Response:
    return _render_index(request)


@app.get("/{path:path}")
async def _spa_fallback(request: Request, path: str) -> Response:
    if path.startswith("api/") or path.endswith(".spans"):
        # API misses stay JSON 404s; view source is never served raw.
        return failure(404, "Not Found")
    response = _serve_file(FRONTEND_DIR, path)
    if response.status_code == 404 and "." not in Path(path).name:
        return _render_index(request)
    return response
