# Spanstack fullstack-react example backend (Milestone 5) — API only.
#
# Run from the repository root:
#   uv run spanstack dev --app examples/fullstack-react/backend/app.py:app
# The Vite frontend (../frontend) proxies /api to http://localhost:8000;
# CORS also allows the Vite dev origin for direct calls.
#
# Environment: DATABASE_URL, SPANSTACK_AUTH_SECRET, SPANSTACK_ENV (development).
from __future__ import annotations

import itertools
import os
from pathlib import Path
from typing import Any

from spanstack_core import Application
from spanstack_http import CORSMiddleware, JSONResponse, Request

BASE_DIR = Path(__file__).resolve().parent

app = Application("fullstack-react", env=os.environ.get("SPANSTACK_ENV", "development"))
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
)

# ---------------------------------------------------------------------------
# INTEGRATION POINT (auth): the only place this example touches spanstack-auth.
# mount_auth registers /api/auth/* (register/login/refresh/logout/me/...)
# and returns the AuthService whose require_auth() is route middleware.
# ---------------------------------------------------------------------------
try:
    from spanstack_auth import AuthConfig, current_user, mount_auth

    auth_service = mount_auth(
        app,
        os.environ.get("DATABASE_URL", f"sqlite:///{BASE_DIR / 'react.sqlite3'}"),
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


# Notes are in-memory and per-user (reset on restart); swap for ORM models
# in a real app.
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
