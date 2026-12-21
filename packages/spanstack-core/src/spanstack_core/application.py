# The Spanstack Application: lifecycle, routing, middleware, ASGI entry point.
#
# Milestone 2: environment profiles, service providers, request context +
# DI scope per request, controller/resource/group shortcuts, template
# rendering, request validation (422 envelope), debug HTML error pages,
# maintenance mode via config/env.
from __future__ import annotations

import contextlib
import html
import inspect
import os
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

from spanstack_http import HTMLResponse, HTTPException, JSONResponse, Request, Response
from spanstack_http.middleware import ASGIApp, Message, Receive, Scope, Send
from spanstack_http.response import error_response
from spanstack_http.websocket import WebSocketConnection
from spanstack_routing import Controller, Router
from spanstack_templates import Environment as TemplateEnvironment
from spanstack_validation import Schema, ValidationError, validate_request

from spanstack_core.config import Config
from spanstack_core.container import Container
from spanstack_core.context import (
    _reset_current_app,
    _reset_current_request,
    _set_current_app,
    _set_current_request,
)
from spanstack_core.logging import configure_logging, get_logger
from spanstack_core.providers import ServiceProvider

Handler = Callable[..., Any]
ExceptionHandler = Callable[[Request, Exception], Any]


class Application:
    """A Spanstack application.

        app = Application("myproject")

        @app.get("/")
        async def home():
            return {"message": "Welcome to Spanstack"}

        @app.get("/users/{id}")
        async def show_user(id: int):
            return {"user_id": id}

    The instance is an ASGI application, so it runs under any ASGI server
    as well as the bundled ``spanstack dev`` server and the test client.
    Environment: ``env=`` or ``SPANSTACK_ENV`` (development/testing/production;
    default production). Debug defaults from the profile unless given.
    """

    def __init__(
        self,
        name: str = "spanstack",
        *,
        debug: bool | None = None,
        env: str | None = None,
        config: Config | None = None,
        templates_dir: str | Path | None = None,
        templates: dict[str, str] | None = None,
    ) -> None:
        self.name = name
        resolved_env = env or os.environ.get("SPANSTACK_ENV", "production")
        self.config = config or Config({"APP_NAME": name})
        if "ENV" not in self.config.as_dict():
            self.config.set("ENV", resolved_env)
        self.config.apply_profile(self.config.env)
        if debug is not None:
            self.config.set("DEBUG", debug)
        self.debug = self.config.debug
        self.env = self.config.env
        self.container = Container()
        self.state: dict[str, Any] = {}
        self.router = Router()
        self.router.app = self
        self.router.dependency_resolver = self.container.resolve
        self.router.controller_factory = lambda cls: self.container.resolve(cls)
        # Duck-typed MVC view engine (spanstack_mvc.ViewEngine), set via
        # set_views()/mvc()/mvc_resource().  Core never imports the MVC
        # package; controllers receive it as ``self.views``.
        self.views: Any = None
        self.logger = get_logger(f"spanstack.{name}")
        configure_logging(level=str(self.config.get("LOG_LEVEL", "INFO")), debug=self.debug)
        self.templates = TemplateEnvironment(templates=templates, directory=templates_dir)
        self._middleware: list[tuple[Callable[..., ASGIApp], dict[str, Any]]] = []
        self._startup_handlers: list[Callable[[], Any]] = []
        self._shutdown_handlers: list[Callable[[], Any]] = []
        self._exception_handlers: dict[type[Exception], ExceptionHandler] = {}
        self._providers: list[ServiceProvider] = []
        self._started = False
        self._asgi_app: ASGIApp | None = None
        self.container.register(Application, self)
        self.container.register(Config, self.config)

    # -- routing shortcuts -------------------------------------------------
    def route(
        self, path: str, methods: tuple[str, ...] = ("GET",), name: str | None = None, **kw: Any
    ):
        return self.router.route(path, methods=methods, name=name, **kw)

    def get(self, path: str, name: str | None = None, **kw: Any):
        return self.router.get(path, name=name, **kw)

    def post(self, path: str, name: str | None = None, **kw: Any):
        return self.router.post(path, name=name, **kw)

    def put(self, path: str, name: str | None = None, **kw: Any):
        return self.router.put(path, name=name, **kw)

    def patch(self, path: str, name: str | None = None, **kw: Any):
        return self.router.patch(path, name=name, **kw)

    def delete(self, path: str, name: str | None = None, **kw: Any):
        return self.router.delete(path, name=name, **kw)

    def group(self, prefix: str = "", **kw: Any) -> Router:
        return self.router.group(prefix, **kw)

    def controller(self, prefix: str, controller_cls: type[Controller], **kw: Any):
        return self.router.controller(prefix, controller_cls, **kw)

    def resource(self, path: str, controller_cls: type[Controller], **kw: Any):
        return self.router.resource(path, controller_cls, **kw)

    # -- MVC wiring (duck-typed; core does not depend on spanstack-mvc) ----
    def set_views(self, engine: Any) -> Any:
        """Attach a view engine (e.g. ``spanstack_mvc.ViewEngine``).

        Stored as ``app.views`` and ``app.router.views`` so controllers
        get it as ``self.views``; the engine's ``router``/``app``
        back-references are filled in when unset.
        """
        self.views = engine
        self.router.views = engine
        if getattr(engine, "router", None) is None:
            with contextlib.suppress(AttributeError):
                engine.router = self.router
        if getattr(engine, "app", None) is None:
            with contextlib.suppress(AttributeError):
                engine.app = self
        return engine

    def mvc(self, prefix: str, controller_cls: type[Controller], views: Any = None, **kw: Any):
        """Register an MVC controller's @action methods under ``prefix``."""
        if views is not None:
            self.set_views(views)
        return self.router.mvc(prefix, controller_cls, views=self.views, **kw)

    def mvc_resource(
        self, path: str, controller_cls: type[Controller], views: Any = None, **kw: Any
    ):
        """Register web resource routes (index/create/store/show/edit/
        update/destroy) for an MVC controller."""
        if views is not None:
            self.set_views(views)
        kw.setdefault("web", True)
        return self.router.resource(path, controller_cls, views=self.views, **kw)

    def websocket(self, path: str, name: str | None = None, **kw: Any):
        """Register a WebSocket handler::

            @app.websocket("/ws")
            async def echo(ws):
                await ws.accept()
                await ws.send_text(await ws.receive_text())

        ``auth=`` hook: ``async def auth(ws) -> bool``; False rejects
        the handshake with close code 1008.
        """
        return self.router.websocket(path, name=name, **kw)

    def api_version(self, version: int | str, **kw: Any) -> Router:
        """Route group prefixed ``/api/v{version}`` (API versioning).

        v1 = app.api_version(1)

        @v1.get("/posts")  # GET /api/v1/posts
        async def posts(): ...
        """
        label = str(version).lstrip("v")
        kw.setdefault("name_prefix", f"api.v{label}.")
        return self.router.group(f"/api/v{label}", **kw)

    def openapi(self, **kw: Any) -> dict[str, Any]:
        """OpenAPI 3.1 document for this app's routes (see openapi.py)."""
        from spanstack_core.openapi import generate_openapi

        return generate_openapi(self, **kw)

    def mount_openapi(
        self,
        path: str = "/openapi.json",
        docs_path: str | None = "/docs",
        *,
        title: str | None = None,
        version: str = "0.1.0",
    ) -> None:
        """Serve the OpenAPI JSON at ``path`` and a docs page at ``docs_path``."""
        from spanstack_core.openapi import docs_html, generate_openapi

        async def openapi_json():
            return JSONResponse(generate_openapi(self, title=title, version=version))

        self.router.add_route(path, openapi_json, methods=("GET",), name="openapi.json")
        if docs_path:
            page = docs_html(title or self.name, path)

            async def openapi_docs():
                return HTMLResponse(page)

            self.router.add_route(docs_path, openapi_docs, methods=("GET",), name="openapi.docs")

    def url_for(self, _route_name: str, **params: Any) -> str:
        return self.router.url_for(_route_name, **params)

    def list_routes(self) -> list[dict[str, Any]]:
        return self.router.list_routes()

    # -- services / middleware / lifecycle ---------------------------------
    def register(self, key: Any, instance: Any) -> None:
        self.container.register(key, instance)

    def resolve(self, key: Any) -> Any:
        return self.container.resolve(key)

    def add_provider(self, provider: ServiceProvider | type[ServiceProvider]) -> ServiceProvider:
        instance = provider() if isinstance(provider, type) else provider
        instance.register(self)
        self._providers.append(instance)
        return instance

    def add_middleware(self, middleware: Callable[..., ASGIApp], **options: Any) -> None:
        self._middleware.append((middleware, options))
        self._asgi_app = None

    def on_startup(self, handler: Callable[[], Any]) -> Callable[[], Any]:
        self._startup_handlers.append(handler)
        return handler

    def on_shutdown(self, handler: Callable[[], Any]) -> Callable[[], Any]:
        self._shutdown_handlers.append(handler)
        return handler

    def on_event(self, event: str) -> Callable[[Callable[[], Any]], Callable[[], Any]]:
        if event == "startup":
            return self.on_startup
        if event == "shutdown":
            return self.on_shutdown
        raise ValueError(f"Unknown event {event!r}; expected 'startup' or 'shutdown'")

    def exception_handler(
        self, exc_type: type[Exception]
    ) -> Callable[[ExceptionHandler], ExceptionHandler]:
        def decorator(handler: ExceptionHandler) -> ExceptionHandler:
            self._exception_handlers[exc_type] = handler
            return handler

        return decorator

    async def startup(self) -> None:
        if self._started:
            return
        token = _set_current_app(self)
        try:
            for provider in self._providers:
                result = provider.boot(self)
                if inspect.isawaitable(result):
                    await result
            for handler in self._startup_handlers:
                result = handler()
                if inspect.isawaitable(result):
                    await result
        finally:
            _reset_current_app(token)
        self._started = True
        self.logger.info("%s started (env=%s debug=%s)", self.name, self.env, self.debug)

    async def shutdown(self) -> None:
        for handler in reversed(self._shutdown_handlers):
            result = handler()
            if inspect.isawaitable(result):
                await result
        self._started = False
        self.logger.info("%s shut down", self.name)

    # -- templates / validation ---------------------------------------------
    def configure_templates(
        self,
        *,
        directory: str | Path | None = None,
        templates: dict[str, str] | None = None,
    ) -> None:
        self.templates = TemplateEnvironment(templates=templates, directory=directory)

    def render_template(
        self,
        name: str,
        context: dict[str, Any] | None = None,
        *,
        status_code: int = 200,
        **kwargs: Any,
    ) -> HTMLResponse:
        merged = {**(context or {}), **kwargs}
        merged.setdefault("app_name", self.name)
        return HTMLResponse(self.templates.render(name, merged), status_code=status_code)

    def render_template_string(
        self,
        source: str,
        context: dict[str, Any] | None = None,
        *,
        status_code: int = 200,
        **kwargs: Any,
    ) -> HTMLResponse:
        merged = {**(context or {}), **kwargs}
        merged.setdefault("app_name", self.name)
        template = self.templates.from_string(source)
        return HTMLResponse(template.render(merged), status_code=status_code)

    async def validate(self, request: Request, schema: Schema, **kw: Any) -> dict[str, Any]:
        """Validate request JSON/form data; raises ValidationError (-> 422)."""
        return await validate_request(request, schema, **kw)

    # -- maintenance mode -----------------------------------------------------
    @property
    def maintenance_mode(self) -> bool:
        return bool(self.config.get("MAINTENANCE_MODE", False))

    def enable_maintenance(self) -> None:
        self.config.set("MAINTENANCE_MODE", True)

    def disable_maintenance(self) -> None:
        self.config.set("MAINTENANCE_MODE", False)

    # -- request handling ----------------------------------------------------
    async def handle(self, request: Request) -> Response:
        await self.startup()
        app_token = _set_current_app(self)
        request_token = _set_current_request(request)
        try:
            with self.container.scope():
                return await self._handle(request)
        finally:
            _reset_current_request(request_token)
            _reset_current_app(app_token)

    async def _handle(self, request: Request) -> Response:
        if self.maintenance_mode and request.path not in ("/health", "/healthz"):
            retry_after = str(self.config.get("MAINTENANCE_RETRY_AFTER", 3600))
            return JSONResponse(
                {
                    "success": False,
                    "error": {"status": 503, "message": "Service under maintenance"},
                },
                status_code=503,
                headers={"retry-after": retry_after},
            )
        try:
            return await self.router.dispatch(request)
        except ValidationError as exc:
            handler = self._find_exception_handler(exc)
            if handler is not None:
                return await self._run_exception_handler(handler, request, exc)
            return JSONResponse(
                {
                    "success": False,
                    "error": {"status": 422, "message": "Validation failed"},
                    "errors": exc.errors,
                },
                status_code=422,
            )
        except HTTPException as exc:
            handler = self._find_exception_handler(exc)
            if handler is not None:
                return await self._run_exception_handler(handler, request, exc)
            return error_response(exc.status_code, exc.detail, exc.headers)
        except Exception as exc:  # noqa: BLE001 - framework boundary
            handler = self._find_exception_handler(exc)
            if handler is not None:
                return await self._run_exception_handler(handler, request, exc)
            self.logger.exception("Unhandled error on %s %s", request.method, request.path)
            if self.debug:
                return HTMLResponse(_debug_error_page(self.name, request, exc), status_code=500)
            return error_response(500, "Internal Server Error")

    def _find_exception_handler(self, exc: Exception) -> ExceptionHandler | None:
        for exc_type in type(exc).__mro__:
            if exc_type in self._exception_handlers:
                return self._exception_handlers[exc_type]
        return None

    @staticmethod
    async def _run_exception_handler(
        handler: ExceptionHandler, request: Request, exc: Exception
    ) -> Response:
        from spanstack_routing import coerce_response

        result = handler(request, exc)
        if inspect.isawaitable(result):
            result = await result
        return coerce_response(result)

    # -- ASGI ------------------------------------------------------------------
    async def _core_asgi(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._lifespan(receive, send)
            return
        if scope["type"] == "websocket":
            await self.startup()
            app_token = _set_current_app(self)
            try:
                with self.container.scope():
                    await self.router.dispatch_websocket(WebSocketConnection(scope, receive, send))
            finally:
                _reset_current_app(app_token)
            return
        if scope["type"] != "http":
            return
        request = Request(scope, receive)
        # Session/CSRF middleware communicate through the ASGI scope.
        if "session" in scope:
            request.session = scope["session"]  # type: ignore[attr-defined]
        if "csrf_token" in scope:
            request.state["csrf_token"] = scope["csrf_token"]
        if "request_id" in scope:
            request.state["request_id"] = scope["request_id"]
        response = await self.handle(request)
        await response(scope, receive, send)

    async def _lifespan(self, receive: Receive, send: Send) -> None:
        while True:
            message: Message = await receive()
            if message["type"] == "lifespan.startup":
                try:
                    await self.startup()
                    await send({"type": "lifespan.startup.complete"})
                except Exception as exc:  # noqa: BLE001
                    await send({"type": "lifespan.startup.failed", "message": str(exc)})
            elif message["type"] == "lifespan.shutdown":
                await self.shutdown()
                await send({"type": "lifespan.shutdown.complete"})
                return

    def _build_asgi(self) -> ASGIApp:
        app: ASGIApp = self._core_asgi
        for middleware, options in reversed(self._middleware):
            app = middleware(app, **options)
        return app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self._asgi_app is None:
            self._asgi_app = self._build_asgi()
        await self._asgi_app(scope, receive, send)


def _debug_error_page(app_name: str, request: Request, exc: Exception) -> str:
    """Brand-styled HTML traceback page — debug mode only, never production.

    Rendered from the shipped ``views/errors/debug.spans`` view (``@view``
    line stripped) through the templates engine, whose autoescape handles
    the raw title/path/traceback strings.  Falls back to the inline page
    below if the view file is missing (e.g. a partial install).
    """
    title = f"{type(exc).__name__}: {exc}"
    path = f"{request.method} {request.path}"
    tb = "".join(traceback.format_exception(exc))
    view_file = Path(__file__).parent / "views" / "errors" / "debug.spans"
    try:
        source = view_file.read_text(encoding="utf-8")
    except OSError:
        source = ""
    if source:
        lines = source.splitlines(keepends=True)
        if lines and lines[0].strip().startswith("@view"):
            lines = lines[1:]
        return (
            TemplateEnvironment()
            .from_string("".join(lines), name="errors/debug")
            .render({"app_name": app_name, "title": title, "path": path, "traceback": tb})
        )
    esc_title, esc_path, esc_tb = html.escape(title), html.escape(path), html.escape(tb)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>{esc_title} — Spanstack debug</title>
<style>
body{{background:#101426;color:#F8FAFC;font-family:Inter,system-ui,sans-serif;margin:2rem}}
h1{{font-family:'Space Grotesk',sans-serif;color:#8B5CF6;font-size:1.4rem}}
.meta{{color:#64748B}} pre{{background:#0b0f1f;border:1px solid #6366F1;border-radius:8px;
padding:1rem;overflow:auto;font-family:'JetBrains Mono',monospace;font-size:.85rem}}
.badge{{color:#06B6D4}}
</style></head><body>
<p class="badge">Spanstack debug — {html.escape(app_name)}</p>
<h1>{esc_title}</h1>
<p class="meta">{esc_path}</p>
<pre>{esc_tb}</pre>
<p class="meta">This page is shown because debug mode is on. Never enable it in production.</p>
</body></html>"""
