# Static file / SPA serving for a built frontend (Milestone 5).
from __future__ import annotations

import mimetypes
import re
from pathlib import Path
from typing import Any

from spanstack_http import FileResponse, JSONResponse, Request, Response

_HASHED_ASSET_RE = re.compile(r"[.-][0-9a-fA-F]{8,}[.-]")
IMMUTABLE_CACHE = "public, max-age=31536000, immutable"
INDEX_CACHE = "no-cache"
DEFAULT_CACHE = "public, max-age=3600"


def cache_control_for(path: Path, *, is_index: bool = False) -> str:
    if is_index or path.name == "index.html":
        return INDEX_CACHE
    if _HASHED_ASSET_RE.search(path.name) or "assets" in path.parts:
        return IMMUTABLE_CACHE
    return DEFAULT_CACHE


def resolve_static_file(dist_dir: str | Path, url_path: str) -> Path | None:
    """Resolve ``url_path`` inside ``dist_dir``; None on traversal/miss."""
    root = Path(dist_dir).resolve()
    relative = url_path.lstrip("/")
    candidate = (root / relative).resolve()
    if candidate != root and root not in candidate.parents:
        return None  # path traversal attempt
    if candidate.is_dir():
        index = candidate / "index.html"
        return index if index.is_file() else None
    return candidate if candidate.is_file() else None


def mount_frontend(
    app: Any,
    dist_dir: str | Path,
    *,
    spa_fallback: bool = True,
    api_prefixes: tuple[str, ...] = ("/api",),
    route_prefix: str = "",
) -> None:
    """Serve a built frontend from ``dist_dir`` on ``app``.

    Mount this LAST (after API routes): it registers a catch-all GET
    route. Hashed assets get immutable cache headers, index.html is
    no-cache, unknown non-API paths fall back to index.html when
    ``spa_fallback`` is on (client-side routing), and path traversal
    outside ``dist_dir`` is rejected.
    """
    root = Path(dist_dir)
    prefix = route_prefix.rstrip("/")

    def serve(request: Request, path: str = "") -> Response:
        url_path = "/" + path if path else "/"
        for api_prefix in api_prefixes:
            if url_path == api_prefix or url_path.startswith(api_prefix.rstrip("/") + "/"):
                return JSONResponse(
                    {"success": False, "error": {"status": 404, "message": "Not Found"}},
                    status_code=404,
                )
        target = resolve_static_file(root, url_path)
        is_index = False
        if target is None and (
            url_path in ("/", "") or (spa_fallback and "." not in Path(url_path).name)
        ):
            target = resolve_static_file(root, "/index.html")
            is_index = True
        if target is None:
            return JSONResponse(
                {"success": False, "error": {"status": 404, "message": "Not Found"}},
                status_code=404,
            )
        media_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        return FileResponse(
            target,
            download=False,
            media_type=media_type,
            headers={"cache-control": cache_control_for(target, is_index=is_index)},
            request=request,
        )

    async def index(request: Request) -> Response:
        return serve(request, "")

    async def catch_all(request: Request, path: str) -> Response:
        return serve(request, path)

    index_route = app.router.add_route(
        f"{prefix}/" if prefix else "/", index, methods=("GET", "HEAD"), name="frontend.index"
    )
    # The frontend owns "/" even if the backend registered a home
    # route; the catch-all below stays last so API routes still win.
    app.router.routes.remove(index_route)
    app.router.routes.insert(0, index_route)
    app.router.add_route(
        f"{prefix}/{{path:path}}",
        catch_all,
        methods=("GET", "HEAD"),
        name="frontend.static",
    )
