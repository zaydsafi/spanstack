# Spanstack Studio backend application (Milestone 7).
#
# ``create_studio_app(workspace, token=None)`` returns a spanstack_core
# Application.  The access token (generated when not supplied) is
# exposed as ``app.state["studio_token"]`` and on the context object at
# ``app.state["studio"]`` (a StudioContext with workspace/logs/watcher/
# tasks/git and a ``close()`` method).  Every ``/api/*`` route requires
# the token via the ``X-Studio-Token`` header or ``?token=`` query and
# answers ``401 {"error": ...}`` otherwise; ``/ws/*`` handshakes without
# a valid token are closed with code 1008.  ``GET /`` and ``/static/*``
# serve the web UI shell without auth (the token rides in the URL the
# CLI prints and the UI sends it back on API calls).
#
# All API bodies are plain JSON; errors are ``{"error": message}``.
# Positions (line/column) are 1-based.  Paths are workspace-relative
# POSIX paths; the workspace root is "".
from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import functools
import json
import mimetypes
import secrets
import threading
from pathlib import Path
from typing import Any

from spanstack_core import Application
from spanstack_http import HTMLResponse, JSONResponse, Request, Response
from spanstack_http.websocket import WebSocketConnection, WebSocketDisconnect
from spanstack_visual import VisualError, VisualService

from spanstack_studio import editor as editor_service
from spanstack_studio.data_service import DataService
from spanstack_studio.debugger import DebugSession
from spanstack_studio.errors import StudioError
from spanstack_studio.git_service import GitService
from spanstack_studio.logs import LogStore
from spanstack_studio.marketplace_service import MarketplaceService
from spanstack_studio.tasks import TaskRunner
from spanstack_studio.terminal import TerminalSession
from spanstack_studio.watcher import FileWatcher
from spanstack_studio.workspace import (
    Workspace,
    load_recent_workspaces,
    record_recent_workspace,
)

__version__ = "0.25.0-alpha"

STATIC_DIR = Path(__file__).parent / "static"

_PLACEHOLDER = """<!DOCTYPE html>
<html lang="en" dir="ltr"><head><meta charset="utf-8">
<title>Spanstack Studio</title></head>
<body style="background:#101426;color:#F8FAFC;font-family:system-ui,sans-serif">
<h1>Spanstack Studio</h1>
<p>Studio backend is running. The web UI assets are not installed yet
(place them in the spanstack_studio/static directory).</p>
</body></html>
"""


class EventBus:
    """Thread-safe fan-out to /ws/events subscribers (one queue each)."""

    def __init__(self) -> None:
        self._subscribers: list[tuple[asyncio.AbstractEventLoop, asyncio.Queue[Any]]] = []
        self._lock = threading.Lock()

    def subscribe(self) -> asyncio.Queue[Any]:
        queue: asyncio.Queue[Any] = asyncio.Queue()
        with self._lock:
            self._subscribers.append((asyncio.get_running_loop(), queue))
        return queue

    def unsubscribe(self, queue: asyncio.Queue[Any]) -> None:
        with self._lock:
            self._subscribers = [item for item in self._subscribers if item[1] is not queue]

    def publish(self, message: dict[str, Any]) -> None:
        with self._lock:
            subscribers = list(self._subscribers)
        for loop, queue in subscribers:
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(queue.put_nowait, message)


class StudioContext:
    """All studio services for one workspace; ``close()`` stops threads."""

    def __init__(
        self,
        workspace: Workspace,
        token: str,
        config_dir: Path | str | None = None,
        watch_interval: float | None = 1.0,
    ) -> None:
        self.workspace = workspace
        self.token = token
        self.config_dir = config_dir
        self.logs = LogStore()
        self.events = EventBus()
        self.git = GitService(workspace)
        self.tasks = TaskRunner(
            workspace,
            log_store=self.logs,
            on_update=lambda task: self.events.publish({"type": "task", "task": task}),
        )
        self.watcher: FileWatcher | None = None
        if watch_interval is not None:
            self.watcher = FileWatcher(
                workspace, on_event=self.events.publish, interval=watch_interval
            )
        self.logs.subscribe(lambda entry: self.events.publish({"type": "log", "log": entry}))

    def start(self) -> None:
        if self.watcher is not None:
            self.watcher.start()

    def close(self) -> None:
        if self.watcher is not None:
            self.watcher.stop()


def _error(exc: StudioError) -> JSONResponse:
    return JSONResponse({"error": exc.message}, status_code=exc.status)


def _guard(handler: Any) -> Any:
    """Wrap a handler so StudioErrors become {"error": ...} JSON."""

    @functools.wraps(handler)  # router inspects the signature for path params
    async def wrapped(request: Request, **params: Any) -> Response:
        try:
            return await handler(request, **params)
        except StudioError as exc:
            return _error(exc)
        except VisualError as exc:
            return JSONResponse({"error": exc.message}, status_code=exc.status)
        except Exception as exc:  # noqa: BLE001 - API boundary, plain JSON errors
            return JSONResponse({"error": f"{type(exc).__name__}: {exc}"}, status_code=500)

    return wrapped


async def _json_body(request: Request) -> dict[str, Any]:
    raw = await request.body()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise StudioError(f"invalid JSON body: {exc}", status=400) from exc
    if not isinstance(data, dict):
        raise StudioError("JSON body must be an object", status=400)
    return data


def _bool_param(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).lower() in ("1", "true", "yes", "on")


def _int_param(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def create_studio_app(
    workspace: Path | str,
    token: str | None = None,
    config_dir: Path | str | None = None,
    watch_interval: float | None = 1.0,
    marketplace_registry: str | Path | None = None,
) -> Application:
    """Build the Studio Application for ``workspace``.

    ``config_dir`` overrides the user config directory used for recent
    workspaces (default: ``$XDG_CONFIG_HOME`` or ``~/.config``); tests
    pass a tmp dir.  ``watch_interval=None`` disables the file watcher.
    ``marketplace_registry`` is a local registry directory or http(s)
    registry URL for the Marketplace view (default:
    ``<workspace>/.spanstack/registry``).
    """
    ws = Workspace(workspace)
    resolved_token = token or secrets.token_urlsafe(24)
    context = StudioContext(ws, resolved_token, config_dir, watch_interval)
    record_recent_workspace(ws.root, config_dir)

    app = Application("spanstack-studio", env="development")
    app.state["studio"] = context
    app.state["studio_token"] = resolved_token
    app.state["studio_workspace"] = str(ws.root)
    visual = VisualService(ws.root)
    app.state["visual"] = visual
    app.on_startup(context.start)
    app.on_shutdown(context.close)
    context.logs.info("studio", f"Spanstack Studio workspace {ws.root}")

    def authorized(request: Request) -> bool:
        supplied = request.headers.get("x-studio-token") or request.query_params.get("token")
        return supplied is not None and secrets.compare_digest(supplied, resolved_token)

    def api(handler: Any) -> Any:
        guarded = _guard(handler)

        @functools.wraps(handler)
        async def wrapped(request: Request, **params: Any) -> Response:
            if not authorized(request):
                return JSONResponse({"error": "unauthorized"}, status_code=401)
            return await guarded(request, **params)

        return wrapped

    # -- UI shell / static -----------------------------------------------------
    @app.get("/")
    async def index(request: Request) -> Response:
        index_file = STATIC_DIR / "index.html"
        if index_file.is_file():
            return HTMLResponse(index_file.read_text(encoding="utf-8"))
        return HTMLResponse(_PLACEHOLDER)

    @app.get("/static/{path:path}")
    async def static_file(request: Request, path: str) -> Response:
        target = (STATIC_DIR / path).resolve()
        if STATIC_DIR.resolve() not in target.parents and target != STATIC_DIR.resolve():
            return JSONResponse({"error": "not found"}, status_code=404)
        if not target.is_file():
            return JSONResponse({"error": "not found"}, status_code=404)
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        return Response(target.read_bytes(), media_type=content_type)

    # -- info / files ------------------------------------------------------------
    @app.get("/api/studio/info")
    @api
    async def studio_info(request: Request) -> Response:
        return JSONResponse(
            {
                "name": "Spanstack Studio",
                "workspace": str(ws.root),
                "version": __version__,
                "token_required": True,
            }
        )

    @app.get("/api/studio/recent")
    @api
    async def studio_recent(request: Request) -> Response:
        return JSONResponse({"recent": load_recent_workspaces(config_dir)})

    @app.get("/api/files/tree")
    @api
    async def files_tree(request: Request) -> Response:
        return JSONResponse(ws.tree(request.query_params.get("path") or None))

    @app.get("/api/files/read")
    @api
    async def files_read(request: Request) -> Response:
        path = request.query_params.get("path")
        if not path:
            raise StudioError("path query parameter is required", status=400)
        return JSONResponse(ws.read(path))

    @app.post("/api/files/write")
    @api
    async def files_write(request: Request) -> Response:
        body = await _json_body(request)
        return JSONResponse(ws.write(str(body.get("path", "")), str(body.get("content", ""))))

    @app.post("/api/files/create")
    @api
    async def files_create(request: Request) -> Response:
        body = await _json_body(request)
        return JSONResponse(
            ws.create(
                str(body.get("path", "")),
                content=str(body.get("content", "")),
                directory=bool(body.get("directory", False)),
            )
        )

    @app.post("/api/files/rename")
    @api
    async def files_rename(request: Request) -> Response:
        body = await _json_body(request)
        return JSONResponse(ws.rename(str(body.get("from", "")), str(body.get("to", ""))))

    @app.post("/api/files/delete")
    @api
    async def files_delete(request: Request) -> Response:
        body = await _json_body(request)
        return JSONResponse(ws.delete(str(body.get("path", ""))))

    # -- search --------------------------------------------------------------------
    @app.get("/api/search")
    @api
    async def search(request: Request) -> Response:
        params = request.query_params
        return JSONResponse(
            ws.search(
                params.get("q", ""),
                regex=_bool_param(params.get("regex", "0")),
                case_sensitive=_bool_param(params.get("case", "0")),
                whole_word=_bool_param(params.get("word", "0")),
            )
        )

    @app.post("/api/search/replace")
    @api
    async def search_replace(request: Request) -> Response:
        body = await _json_body(request)
        return JSONResponse(
            ws.replace(
                str(body.get("q", "")),
                str(body.get("replacement", "")),
                regex=_bool_param(body.get("regex", False)),
                case_sensitive=_bool_param(body.get("case", False)),
                whole_word=_bool_param(body.get("word", False)),
                dry_run=_bool_param(body.get("dry_run", False)),
            )
        )

    @app.post("/api/search/undo")
    @api
    async def search_undo(request: Request) -> Response:
        return JSONResponse(ws.undo_replace())

    # -- editor ----------------------------------------------------------------------
    def _editor_content(body: dict[str, Any]) -> tuple[str, str]:
        path = str(body.get("path", ""))
        content = body.get("content")
        if content is None:
            content = ws.read_text(path)
        return path, str(content)

    @app.post("/api/editor/diagnostics")
    @api
    async def editor_diagnostics(request: Request) -> Response:
        path, content = _editor_content(await _json_body(request))
        return JSONResponse({"diagnostics": editor_service.diagnostics_for(path, content)})

    @app.get("/api/editor/symbols")
    @api
    async def editor_symbols(request: Request) -> Response:
        path = request.query_params.get("path", "")
        content = ws.read_text(path)
        return JSONResponse({"symbols": editor_service.symbols_for(path, content)})

    @app.post("/api/editor/completion")
    @api
    async def editor_completion(request: Request) -> Response:
        body = await _json_body(request)
        path, content = _editor_content(body)
        items = editor_service.completions_for(
            path,
            content,
            _int_param(body.get("line"), 1),
            _int_param(body.get("column"), 1),
            workspace=ws,
        )
        return JSONResponse({"items": items})

    @app.post("/api/editor/hover")
    @api
    async def editor_hover(request: Request) -> Response:
        body = await _json_body(request)
        path, content = _editor_content(body)
        contents = editor_service.hover_for(
            path,
            content,
            _int_param(body.get("line"), 1),
            _int_param(body.get("column"), 1),
            workspace=ws,
        )
        return JSONResponse({"contents": contents})

    @app.post("/api/editor/definition")
    @api
    async def editor_definition(request: Request) -> Response:
        body = await _json_body(request)
        path, content = _editor_content(body)
        locations = editor_service.definition_for(
            path,
            content,
            _int_param(body.get("line"), 1),
            _int_param(body.get("column"), 1),
            workspace=ws,
        )
        return JSONResponse({"locations": locations})

    @app.post("/api/editor/format")
    @api
    async def editor_format(request: Request) -> Response:
        body = await _json_body(request)
        path, content = _editor_content(body)
        formatted, changed = editor_service.format_content(path, content)
        return JSONResponse({"content": formatted, "changed": changed})

    # -- settings / logs ---------------------------------------------------------------
    @app.get("/api/settings")
    @api
    async def settings_get(request: Request) -> Response:
        return JSONResponse({"settings": ws.get_settings()})

    @app.put("/api/settings")
    @api
    async def settings_put(request: Request) -> Response:
        body = await _json_body(request)
        settings = body.get("settings", body)
        return JSONResponse({"settings": ws.put_settings(settings)})

    @app.get("/api/logs")
    @api
    async def logs_get(request: Request) -> Response:
        params = request.query_params
        return JSONResponse(
            {
                "logs": context.logs.query(
                    level=params.get("level") or None,
                    source=params.get("source") or None,
                    q=params.get("q") or None,
                    limit=_int_param(params.get("limit"), 200),
                )
            }
        )

    @app.post("/api/logs")
    @api
    async def logs_post(request: Request) -> Response:
        body = await _json_body(request)
        entry = context.logs.append(
            str(body.get("level", "info")),
            str(body.get("source", "ui")),
            str(body.get("message", "")),
        )
        return JSONResponse({"ok": True, "log": entry})

    # -- tasks ----------------------------------------------------------------------------
    @app.post("/api/tasks/run")
    @api
    async def tasks_run(request: Request) -> Response:
        body = await _json_body(request)
        task = context.tasks.run(argv=body.get("argv"), preset=body.get("preset"))
        return JSONResponse(task, status_code=201)

    @app.get("/api/tasks")
    @api
    async def tasks_list(request: Request) -> Response:
        return JSONResponse({"tasks": context.tasks.list_tasks()})

    @app.get("/api/tasks/{task_id}")
    @api
    async def tasks_get(request: Request, task_id: str) -> Response:
        return JSONResponse(context.tasks.get_task(task_id))

    @app.post("/api/tasks/{task_id}/cancel")
    @api
    async def tasks_cancel(request: Request, task_id: str) -> Response:
        return JSONResponse(context.tasks.cancel(task_id))

    # -- git --------------------------------------------------------------------------------
    git = context.git

    @app.get("/api/git/status")
    @api
    async def git_status(request: Request) -> Response:
        return JSONResponse(git.status())

    @app.get("/api/git/diff")
    @api
    async def git_diff(request: Request) -> Response:
        params = request.query_params
        return JSONResponse(
            git.diff(path=params.get("path") or None, staged=_bool_param(params.get("staged", "0")))
        )

    @app.post("/api/git/stage")
    @api
    async def git_stage(request: Request) -> Response:
        return JSONResponse(git.stage((await _json_body(request)).get("paths")))

    @app.post("/api/git/unstage")
    @api
    async def git_unstage(request: Request) -> Response:
        return JSONResponse(git.unstage((await _json_body(request)).get("paths")))

    @app.post("/api/git/discard")
    @api
    async def git_discard(request: Request) -> Response:
        body = await _json_body(request)
        return JSONResponse(git.discard(body.get("paths"), confirm=body.get("confirm") is True))

    @app.post("/api/git/commit")
    @api
    async def git_commit(request: Request) -> Response:
        body = await _json_body(request)
        return JSONResponse(git.commit(str(body.get("message", ""))))

    @app.get("/api/git/log")
    @api
    async def git_log(request: Request) -> Response:
        return JSONResponse(git.log(_int_param(request.query_params.get("limit"), 20)))

    @app.get("/api/git/branches")
    @api
    async def git_branches(request: Request) -> Response:
        return JSONResponse(git.branches())

    @app.post("/api/git/branch")
    @api
    async def git_branch(request: Request) -> Response:
        return JSONResponse(git.create_branch((await _json_body(request)).get("name")))

    @app.post("/api/git/switch")
    @api
    async def git_switch(request: Request) -> Response:
        return JSONResponse(git.switch_branch((await _json_body(request)).get("name")))

    @app.get("/api/git/stash")
    @api
    async def git_stash_list(request: Request) -> Response:
        return JSONResponse(git.stash_list())

    @app.post("/api/git/stash")
    @api
    async def git_stash(request: Request) -> Response:
        body = await _json_body(request)
        return JSONResponse(git.stash(str(body.get("action", "")), message=body.get("message")))

    @app.get("/api/git/blame")
    @api
    async def git_blame(request: Request) -> Response:
        path = request.query_params.get("path", "")
        return JSONResponse(git.blame(path))

    # -- visual builder (Milestone 8) ---------------------------------------------
    # Plain-JSON responses matching the rest of the Studio API; errors are
    # {"error": message}.  All routes require the studio token (via @api).
    async def _upload(request: Request) -> tuple[str, bytes]:
        """Accept a multipart file field or JSON {filename, contentBase64}."""
        if request.content_type == "multipart/form-data":
            form = await request.form_data()
            upload = form.get_file("file") or next(iter(form.files.values()), None)
            if upload is None:
                raise StudioError("multipart body needs a file field", status=400)
            return upload.filename, upload.content
        body = await _json_body(request)
        encoded = str(
            body.get("contentBase64") or body.get("content_base64") or body.get("data") or ""
        )
        try:
            content = base64.b64decode(encoded, validate=True) if encoded else b""
        except (binascii.Error, ValueError) as exc:
            raise StudioError(f"invalid contentBase64: {exc}", status=400) from exc
        return str(body.get("filename") or body.get("name") or "upload"), content

    @app.get("/api/visual/components")
    @api
    async def visual_components(request: Request) -> Response:
        return JSONResponse(visual.library())

    @app.get("/api/visual/projects")
    @api
    async def visual_projects_list(request: Request) -> Response:
        return JSONResponse({"projects": visual.list_projects()})

    @app.post("/api/visual/projects")
    @api
    async def visual_projects_create(request: Request) -> Response:
        body = await _json_body(request)
        document = visual.create_project(
            str(body.get("name") or ""),
            template=str(body.get("template") or "blank"),
            project_id=body.get("id"),
        )
        return JSONResponse({"project": document}, status_code=201)

    @app.get("/api/visual/projects/{project_id}")
    @api
    async def visual_project_get(request: Request, project_id: str) -> Response:
        return JSONResponse({"project": visual.get_project(project_id)})

    @app.put("/api/visual/projects/{project_id}")
    @api
    async def visual_project_put(request: Request, project_id: str) -> Response:
        body = await _json_body(request)
        document = body.get("project", body)
        return JSONResponse({"project": visual.save_project(project_id, document)})

    @app.delete("/api/visual/projects/{project_id}")
    @api
    async def visual_project_delete(request: Request, project_id: str) -> Response:
        return JSONResponse(visual.delete_project(project_id))

    @app.post("/api/visual/projects/{project_id}/pages")
    @api
    async def visual_page_add(request: Request, project_id: str) -> Response:
        body = await _json_body(request)
        document = visual.add_page(project_id, str(body.get("name") or "Page"), body.get("route"))
        return JSONResponse({"project": document}, status_code=201)

    @app.put("/api/visual/projects/{project_id}/pages/{page_id}")
    @api
    async def visual_page_put(request: Request, project_id: str, page_id: str) -> Response:
        body = await _json_body(request)
        return JSONResponse({"project": visual.update_page(project_id, page_id, body)})

    @app.delete("/api/visual/projects/{project_id}/pages/{page_id}")
    @api
    async def visual_page_delete(request: Request, project_id: str, page_id: str) -> Response:
        return JSONResponse({"project": visual.delete_page(project_id, page_id)})

    @app.post("/api/visual/projects/{project_id}/patch")
    @api
    async def visual_patch(request: Request, project_id: str) -> Response:
        body = await _json_body(request)
        document = visual.patch(project_id, str(body.get("pageId") or ""), body.get("op") or {})
        return JSONResponse({"project": document})

    @app.get("/api/visual/projects/{project_id}/history")
    @api
    async def visual_history_list(request: Request, project_id: str) -> Response:
        return JSONResponse({"history": visual.list_history(project_id)})

    @app.post("/api/visual/projects/{project_id}/history")
    @api
    async def visual_history_create(request: Request, project_id: str) -> Response:
        body = await _json_body(request)
        snapshot = visual.create_snapshot(project_id, body.get("name"))
        return JSONResponse({"snapshot": snapshot}, status_code=201)

    @app.post("/api/visual/projects/{project_id}/history/{version}/restore")
    @api
    async def visual_history_restore(request: Request, project_id: str, version: str) -> Response:
        return JSONResponse({"project": visual.restore_history(project_id, version)})

    @app.post("/api/visual/projects/{project_id}/generate")
    @api
    async def visual_generate(request: Request, project_id: str) -> Response:
        body = await _json_body(request)
        report = visual.generate_project(
            project_id,
            target=str(body.get("target") or "html"),
            styling=str(body.get("styling") or "css"),
            output_dir=body.get("outputDir"),
            force=bool(body.get("force", False)),
            component_per_file=bool(body.get("componentPerFile", False)),
        )
        return JSONResponse({"report": report})

    @app.get("/api/visual/projects/{project_id}/export")
    @api
    async def visual_export(request: Request, project_id: str) -> Response:
        return Response(
            visual.export_zip(project_id),
            media_type="application/zip",
            headers={
                "content-disposition": f'attachment; filename="{project_id}.spanstack-visual.zip"'
            },
        )

    @app.post("/api/visual/import")
    @api
    async def visual_import(request: Request) -> Response:
        if request.content_type in ("application/zip", "application/x-zip-compressed"):
            document = visual.import_zip(await request.body())
        elif request.content_type == "multipart/form-data":
            filename, content = await _upload(request)
            if filename.lower().endswith(".zip"):
                document = visual.import_zip(content)
            else:
                document = visual.import_project(json.loads(content or b"{}"))
        else:
            body = await _json_body(request)
            if body.get("contentBase64"):
                _filename, content = await _upload(request)
                document = visual.import_zip(content)
            else:
                document = visual.import_project(body.get("project", body))
        return JSONResponse({"project": document}, status_code=201)

    @app.post("/api/visual/assets")
    @api
    async def visual_asset_upload(request: Request) -> Response:
        filename, content = await _upload(request)
        return JSONResponse({"asset": visual.upload_asset(filename, content)}, status_code=201)

    @app.get("/api/visual/assets")
    @api
    async def visual_assets_list(request: Request) -> Response:
        return JSONResponse({"assets": visual.list_assets()})

    @app.get("/api/visual/assets/{name}")
    @api
    async def visual_asset_get(request: Request, name: str) -> Response:
        path = visual.asset_path(name)
        return Response(path.read_bytes(), media_type=visual.asset_media_type(name))

    @app.get("/api/visual/components/shared")
    @api
    async def visual_shared_components(request: Request) -> Response:
        return JSONResponse({"components": visual.list_shared_components()})

    @app.post("/api/visual/components/shared")
    @api
    async def visual_shared_component_upsert(request: Request) -> Response:
        body = await _json_body(request)
        component = visual.upsert_shared_component(body.get("component", body))
        return JSONResponse({"component": component}, status_code=201)

    @app.delete("/api/visual/components/shared/{component_id}")
    @api
    async def visual_shared_component_delete(request: Request, component_id: str) -> Response:
        return JSONResponse(visual.delete_shared_component(component_id))

    @app.get("/api/visual/themes")
    @api
    async def visual_themes(request: Request) -> Response:
        return JSONResponse({"themes": visual.library()["themes"]})

    @app.post("/api/visual/themes")
    @api
    async def visual_theme_upsert(request: Request) -> Response:
        body = await _json_body(request)
        theme = visual.upsert_shared_theme(body.get("theme", body))
        return JSONResponse({"theme": theme}, status_code=201)

    @app.delete("/api/visual/themes/{name}")
    @api
    async def visual_theme_delete(request: Request, name: str) -> Response:
        return JSONResponse(visual.delete_shared_theme(name))

    @app.post("/api/visual/projects/{project_id}/theme")
    @api
    async def visual_theme_apply(request: Request, project_id: str) -> Response:
        body = await _json_body(request)
        document = visual.apply_theme(project_id, body.get("theme", body.get("name")))
        return JSONResponse({"project": document})

    # -- data ecosystem (Milestone 9) ----------------------------------------------
    # Workbooks live in .spanstack/data/<id>.json (workspace-confined).  The
    # spanstack-data core package is a lazy import inside DataService: without
    # it these routes answer 501 and Studio still starts.
    data = DataService(ws.root)
    app.state["data"] = data

    def _download(content: bytes, media_type: str, filename: str) -> Response:
        return Response(
            content,
            media_type=media_type,
            headers={"content-disposition": f'attachment; filename="{filename}"'},
        )

    @app.get("/api/data/info")
    @api
    async def data_info(request: Request) -> Response:
        return JSONResponse(data.info())

    @app.get("/api/data/workbooks")
    @api
    async def data_workbooks_list(request: Request) -> Response:
        return JSONResponse({"workbooks": data.list_workbooks()})

    @app.post("/api/data/workbooks")
    @api
    async def data_workbooks_create(request: Request) -> Response:
        body = await _json_body(request)
        workbook = data.create_workbook(str(body.get("name") or "Workbook"))
        return JSONResponse({"workbook": workbook}, status_code=201)

    @app.post("/api/data/import")
    @api
    async def data_import(request: Request) -> Response:
        filename, content = await _upload(request)
        workbook = data.import_workbook(filename, content)
        return JSONResponse({"workbook": workbook}, status_code=201)

    @app.get("/api/data/workbooks/{workbook_id}")
    @api
    async def data_workbook_get(request: Request, workbook_id: str) -> Response:
        return JSONResponse({"workbook": data.get_workbook(workbook_id)})

    @app.delete("/api/data/workbooks/{workbook_id}")
    @api
    async def data_workbook_delete(request: Request, workbook_id: str) -> Response:
        return JSONResponse(data.delete_workbook(workbook_id))

    @app.post("/api/data/workbooks/{workbook_id}/cell")
    @api
    async def data_cell_edit(request: Request, workbook_id: str) -> Response:
        body = await _json_body(request)
        workbook = data.edit_cell(
            workbook_id,
            body.get("sheet"),
            str(body.get("ref") or ""),
            body.get("value"),
        )
        return JSONResponse({"workbook": workbook})

    @app.post("/api/data/workbooks/{workbook_id}/sheets")
    @api
    async def data_sheet_add(request: Request, workbook_id: str) -> Response:
        body = await _json_body(request)
        workbook = data.add_sheet(workbook_id, str(body.get("name") or ""))
        return JSONResponse({"workbook": workbook}, status_code=201)

    @app.delete("/api/data/workbooks/{workbook_id}/sheets/{sheet_name}")
    @api
    async def data_sheet_delete(request: Request, workbook_id: str, sheet_name: str) -> Response:
        return JSONResponse({"workbook": data.delete_sheet(workbook_id, sheet_name)})

    @app.post("/api/data/workbooks/{workbook_id}/structure")
    @api
    async def data_structure(request: Request, workbook_id: str) -> Response:
        body = await _json_body(request)
        workbook = data.structure(
            workbook_id,
            body.get("sheet"),
            str(body.get("kind") or ""),
            str(body.get("action") or ""),
            _int_param(body.get("index"), 1),
            _int_param(body.get("count"), 1),
        )
        return JSONResponse({"workbook": workbook})

    @app.post("/api/data/workbooks/{workbook_id}/table")
    @api
    async def data_table(request: Request, workbook_id: str) -> Response:
        body = await _json_body(request)
        result = data.sheet_table(
            workbook_id,
            body.get("sheet"),
            sort=body.get("sort") if isinstance(body.get("sort"), dict) else None,
            filter_spec=body.get("filter") if isinstance(body.get("filter"), dict) else None,
            limit=body.get("limit"),
        )
        return JSONResponse(result)

    @app.post("/api/data/workbooks/{workbook_id}/analytics")
    @api
    async def data_analytics(request: Request, workbook_id: str) -> Response:
        body = await _json_body(request)
        result = data.analytics(
            workbook_id,
            body.get("sheet"),
            str(body.get("operation") or ""),
            body.get("params") if isinstance(body.get("params"), dict) else {},
        )
        return JSONResponse(result)

    @app.post("/api/data/workbooks/{workbook_id}/chart")
    @api
    async def data_chart(request: Request, workbook_id: str) -> Response:
        body = await _json_body(request)
        spec: dict[str, Any] = body["spec"] if isinstance(body.get("spec"), dict) else body
        return JSONResponse(data.chart(workbook_id, body.get("sheet"), spec))

    @app.post("/api/data/workbooks/{workbook_id}/report")
    @api
    async def data_report(request: Request, workbook_id: str) -> Response:
        body = await _json_body(request)
        return JSONResponse(data.report_html(workbook_id, body.get("sheet"), body))

    @app.post("/api/data/workbooks/{workbook_id}/report/download")
    @api
    async def data_report_download(request: Request, workbook_id: str) -> Response:
        body = await _json_body(request)
        output_format = str(body.get("format") or request.query_params.get("format") or "html")
        content, media_type, filename = data.report_download(
            workbook_id, body.get("sheet"), body, output_format
        )
        return _download(content, media_type, filename)

    @app.get("/api/data/workbooks/{workbook_id}/report/download")
    @api
    async def data_report_download_get(request: Request, workbook_id: str) -> Response:
        params = request.query_params
        body = {
            "title": params.get("title") or "Report",
            "includeTable": _bool_param(params.get("table", "1")),
            "includeChart": _bool_param(params.get("chart", "0")),
            "includeKpis": _bool_param(params.get("kpis", "0")),
        }
        content, media_type, filename = data.report_download(
            workbook_id,
            params.get("sheet"),
            body,
            str(params.get("format") or "html"),
        )
        return _download(content, media_type, filename)

    @app.get("/api/data/workbooks/{workbook_id}/export")
    @api
    async def data_export(request: Request, workbook_id: str) -> Response:
        params = request.query_params
        content, media_type, filename = data.export_workbook(
            workbook_id,
            str(params.get("format") or "xlsx"),
            params.get("sheet"),
        )
        return _download(content, media_type, filename)

    # -- marketplace (Milestone 12) ----------------------------------------------------------
    # Local/private registry by default (<workspace>/.spanstack/registry);
    # installs are workspace-confined (<workspace>/plugins + lockfile).
    # spanstack-registry is a lazy import: without it these routes answer 501.
    marketplace = MarketplaceService(ws.root, registry=marketplace_registry)
    app.state["marketplace"] = marketplace

    @app.get("/api/marketplace/info")
    @api
    async def marketplace_info(request: Request) -> Response:
        return JSONResponse(marketplace.info())

    @app.get("/api/marketplace/browse")
    @api
    async def marketplace_browse(request: Request) -> Response:
        params = request.query_params
        return JSONResponse(
            marketplace.browse(
                query=params.get("q", ""),
                category=params.get("category") or None,
                sort=params.get("sort") or "downloads",
            )
        )

    @app.get("/api/marketplace/search")
    @api
    async def marketplace_search(request: Request) -> Response:
        params = request.query_params
        result = marketplace.browse(
            query=params.get("q", ""), category=params.get("category") or None
        )
        return JSONResponse({"packages": result["packages"]})

    @app.get("/api/marketplace/packages/{name}")
    @api
    async def marketplace_detail(request: Request, name: str) -> Response:
        return JSONResponse(marketplace.detail(name))

    @app.post("/api/marketplace/install")
    @api
    async def marketplace_install(request: Request) -> Response:
        body = await _json_body(request)
        result = marketplace.install(
            str(body.get("name") or ""),
            version_range=body.get("version_range") or body.get("versionRange"),
            enable=bool(body.get("enable", False)),
        )
        return JSONResponse(result, status_code=201)

    @app.get("/api/marketplace/installed")
    @api
    async def marketplace_installed(request: Request) -> Response:
        return JSONResponse(marketplace.installed())

    @app.get("/api/marketplace/updates")
    @api
    async def marketplace_updates(request: Request) -> Response:
        return JSONResponse(marketplace.updates())

    @app.post("/api/marketplace/packages/{name}/reviews")
    @api
    async def marketplace_review(request: Request, name: str) -> Response:
        body = await _json_body(request)
        result = marketplace.rate(
            name,
            user=str(body.get("user") or "studio"),
            rating=_int_param(body.get("rating"), 0),
            text=str(body.get("text") or ""),
        )
        return JSONResponse(result, status_code=201)

    # -- websockets ----------------------------------------------------------------------------
    def ws_authorized(ws_connection: WebSocketConnection) -> bool:
        supplied = ws_connection.headers.get("x-studio-token") or ws_connection.query_params.get(
            "token"
        )
        return supplied is not None and secrets.compare_digest(supplied, resolved_token)

    @app.websocket("/ws/events")
    async def ws_events(ws_connection: WebSocketConnection) -> None:
        if not ws_authorized(ws_connection):
            await ws_connection.close(1008, "unauthorized")
            return
        await ws_connection.accept()
        queue = context.events.subscribe()
        sender = asyncio.create_task(_forward_queue(ws_connection, queue))
        try:
            while True:
                await ws_connection.receive_text()  # client pings/messages ignored
        except WebSocketDisconnect:
            pass
        finally:
            sender.cancel()
            context.events.unsubscribe(queue)

    @app.websocket("/ws/terminal")
    async def ws_terminal(ws_connection: WebSocketConnection) -> None:
        if not ws_authorized(ws_connection):
            await ws_connection.close(1008, "unauthorized")
            return
        await ws_connection.accept()
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

        def enqueue(message: dict[str, Any]) -> None:
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(queue.put_nowait, message)

        session = TerminalSession(
            ws.root,
            on_output=lambda data: enqueue({"type": "output", "data": data}),
            on_exit=lambda code: enqueue({"type": "exit", "code": code}),
        )
        sender = asyncio.create_task(_forward_queue(ws_connection, queue))
        try:
            while True:
                message = await ws_connection.receive_json()
                kind = message.get("type")
                if kind == "input":
                    session.write(str(message.get("data", "")))
                elif kind == "resize":
                    session.resize(
                        _int_param(message.get("cols"), 80),
                        _int_param(message.get("rows"), 24),
                    )
                elif kind == "kill":
                    session.kill()
        except (WebSocketDisconnect, ValueError):
            pass
        finally:
            session.kill()
            sender.cancel()

    @app.websocket("/ws/debug")
    async def ws_debug(ws_connection: WebSocketConnection) -> None:
        if not ws_authorized(ws_connection):
            await ws_connection.close(1008, "unauthorized")
            return
        await ws_connection.accept()
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

        def enqueue(message: dict[str, Any]) -> None:
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(queue.put_nowait, message)

        session: DebugSession | None = None
        sender = asyncio.create_task(_forward_queue(ws_connection, queue))
        try:
            while True:
                message = await ws_connection.receive_json()
                kind = message.get("type")
                try:
                    if kind == "launch":
                        if session is not None:
                            session.stop()
                        session = DebugSession(
                            ws,
                            str(message.get("path", "")),
                            breakpoints=[
                                _int_param(item, 0) for item in (message.get("breakpoints") or [])
                            ],
                            on_event=enqueue,
                        )
                        session.launch()
                    elif session is None:
                        raise StudioError("no debug session; send launch first", status=409)
                    elif kind == "continue":
                        session.resume()
                    elif kind == "stepOver":
                        session.step_over()
                    elif kind == "stepInto":
                        session.step_into()
                    elif kind == "stepOut":
                        session.step_out()
                    elif kind == "pause":
                        session.pause()
                    elif kind == "stop":
                        session.stop()
                    elif kind == "setBreakpoints":
                        session.set_breakpoints(
                            [_int_param(item, 0) for item in (message.get("breakpoints") or [])]
                        )
                    elif kind == "evaluate":
                        # evaluate blocks until the debug thread answers;
                        # run it off the event loop.
                        result = await asyncio.to_thread(
                            session.evaluate, str(message.get("expr", ""))
                        )
                        enqueue({"type": "evaluateResult", "result": result})
                    else:
                        raise StudioError(f"unknown debug message type {kind!r}", status=400)
                except StudioError as exc:
                    enqueue({"type": "error", "message": exc.message})
        except (WebSocketDisconnect, ValueError):
            pass
        finally:
            if session is not None:
                session.stop()
            sender.cancel()

    return app


async def _forward_queue(
    ws_connection: WebSocketConnection, queue: asyncio.Queue[dict[str, Any]]
) -> None:
    try:
        while True:
            message = await queue.get()
            await ws_connection.send_json(message)
    except (asyncio.CancelledError, WebSocketDisconnect, RuntimeError):
        pass
