# Router implementation.
#
# Patterns look like "/users/{id:int}", "/posts/{slug:slug}",
# "/files/{path:path}" or "/posts/{id:int?}" (optional parameter — matches
# both "/posts" and "/posts/5"). A bare "{id}" matches a string segment;
# if the handler annotates that parameter as int/float, the value is
# converted (a failed conversion is a 404).
#
# Milestone 2 additions: route groups (prefix + shared middleware +
# name prefix + subdomain), per-route middleware, regex constraints,
# optional parameters, subdomain matching, resource/controller routes,
# route-model binding hooks, handler dependency injection by annotation,
# and a bounded match cache (compiled regexes are reused; no performance
# claims are made — see brief §4.4).
#
# Route-level middleware is request-level: ``async def mw(request, next)``
# returning a Response, where ``await next(request)`` runs the rest of the
# chain. Application-level ASGI middleware (CORS, sessions, ...) is added
# with ``app.add_middleware(...)`` instead.
from __future__ import annotations

import contextlib
import inspect
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, get_type_hints

from spanstack_http import HTTPException, JSONResponse, Request, Response, TextResponse
from spanstack_http.response import error_response
from spanstack_http.websocket import WebSocketConnection, WebSocketDisconnect

from spanstack_routing.controllers import (
    RESOURCE_ACTIONS,
    WEB_RESOURCE_ROUTES,
    Controller,
    controller_actions,
    controller_middleware,
)

Handler = Callable[..., Any]
RouteMiddleware = Callable[[Request, Callable[[Request], Awaitable[Response]]], Awaitable[Response]]
Binder = Callable[..., Any]

_CONVERTERS: dict[str, tuple[str, Callable[[str], Any]]] = {
    "str": (r"[^/]+", str),
    "int": (r"-?\d+", int),
    "float": (r"-?\d+(?:\.\d+)?", float),
    "slug": (r"[-a-zA-Z0-9_]+", str),
    "path": (r".+", str),
    "uuid": (
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
        uuid.UUID,
    ),
}
_PARAM_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)(?::([a-z]+))?(\?)?\}")
_CACHE_LIMIT = 1024


def coerce_response(result: Any) -> Response:
    """Turn a handler return value into a Response."""
    if isinstance(result, Response):
        return result
    if isinstance(result, (dict, list)):
        return JSONResponse(result)
    if isinstance(result, str):
        return TextResponse(result)
    if isinstance(result, (bytes, bytearray)):
        return Response(bytes(result))
    if result is None:
        return Response(b"", status_code=204)
    return JSONResponse(result)


@dataclass
class Route:
    path: str
    methods: tuple[str, ...]
    handler: Handler
    name: str | None = None
    middleware: tuple[RouteMiddleware, ...] = ()
    subdomain: str | None = None
    constraints: dict[str, str] | None = None
    binders: dict[str, Binder] | None = None
    controller: type[Controller] | None = None
    # Milestone 5 OpenAPI metadata: validation Schema (or JSON-schema
    # dict) for the request body, response schemas by status code,
    # and documentation/security hints.
    schema: Any = None
    responses: dict[int, Any] | None = None
    summary: str | None = None
    description: str | None = None
    tags: tuple[str, ...] = ()
    security: bool | list[Any] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    _param_types: dict[str, str] = field(init=False, repr=False, default_factory=dict)
    _regex: re.Pattern[str] = field(init=False, repr=False)
    _converters: dict[str, Callable[[str], Any]] = field(init=False, repr=False)
    _optional: set[str] = field(init=False, repr=False)
    _subdomain_regex: re.Pattern[str] | None = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if not self.path.startswith("/"):
            raise ValueError(f"Route path must start with '/': {self.path!r}")
        self.methods = tuple(m.upper() for m in self.methods)
        self._converters = {}
        self._param_types = {}
        self._optional = set()
        constraints = self.constraints or {}
        pattern = ""
        pos = 0
        for match in _PARAM_RE.finditer(self.path):
            literal = self.path[pos : match.start()]
            param = match.group(1)
            converter_name = match.group(2) or "str"
            optional = match.group(3)
            if converter_name not in _CONVERTERS:
                raise ValueError(f"Unknown converter {converter_name!r} in {self.path!r}")
            regex, converter = _CONVERTERS[converter_name]
            if param in constraints:
                regex = constraints[param]
            self._converters[param] = converter
            self._param_types[param] = converter_name
            segment = f"(?P<{param}>{regex})"
            if optional:
                self._optional.add(param)
                # "/posts/{id?}" -> "/posts" + optional "/5"
                if literal.endswith("/"):
                    pattern += re.escape(literal[:-1]) + f"(?:/{segment})?"
                else:
                    pattern += re.escape(literal) + f"(?:{segment})?"
            else:
                pattern += re.escape(literal) + segment
            pos = match.end()
        pattern += re.escape(self.path[pos:])
        self._regex = re.compile(f"^{pattern}$")
        self._subdomain_regex = self._compile_subdomain(self.subdomain)

    @staticmethod
    def _compile_subdomain(subdomain: str | None) -> re.Pattern[str] | None:
        if not subdomain:
            return None
        # "api" matches host label api.*; "{tenant}" captures the label;
        # "api.example.com" matches that exact host.
        pattern = ""
        pos = 0
        for match in _PARAM_RE.finditer(subdomain):
            pattern += re.escape(subdomain[pos : match.start()])
            pattern += f"(?P<{match.group(1)}>[^.]+)"
            pos = match.end()
        pattern += re.escape(subdomain[pos:])
        if "." not in subdomain:
            pattern += r"(?:\..*)?"
        return re.compile(f"^{pattern}$", re.IGNORECASE)

    @property
    def param_names(self) -> list[str]:
        return list(self._converters)

    @property
    def param_types(self) -> dict[str, str]:
        """Path parameter name -> converter name (str/int/float/...)."""
        return dict(self._param_types)

    @property
    def optional_params(self) -> set[str]:
        return set(self._optional)

    def match_host(self, host: str) -> dict[str, Any] | None:
        if self._subdomain_regex is None:
            return {}
        match = self._subdomain_regex.match(host.split(":")[0])
        if match is None:
            return None
        return dict(match.groupdict())

    def match_path(self, path: str) -> dict[str, Any] | None:
        match = self._regex.match(path)
        if match is None:
            return None
        params: dict[str, Any] = {}
        for name, raw in match.groupdict().items():
            if raw is None:  # optional parameter not present
                params[name] = None
                continue
            try:
                params[name] = self._converters[name](raw)
            except (ValueError, TypeError):
                return None
        # Honour handler annotations for bare {param} segments, e.g. id: int.
        try:
            hints: dict[str, inspect.Parameter] = dict(inspect.signature(self.handler).parameters)
        except (TypeError, ValueError):
            hints = {}
        for name, value in list(params.items()):
            param = hints.get(name)
            if param is not None and isinstance(value, str):
                annotation = param.annotation
                if annotation in (int, float) or annotation in ("int", "float"):
                    converter = int if annotation in (int, "int") else float
                    try:
                        params[name] = converter(value)
                    except ValueError:
                        return None
        return params

    def build_url(self, **params: Any) -> str:
        missing = [
            name for name in self.param_names if name not in params and name not in self._optional
        ]
        if missing:
            raise ValueError(f"Missing parameters for route {self.path!r}: {missing}")

        def replace(match: re.Match[str]) -> str:
            value = params.get(match.group(1))
            return "" if value is None else str(value)

        url = _PARAM_RE.sub(replace, self.path)
        url = re.sub(r"/{2,}", "/", url)
        if len(url) > 1 and url.endswith("/"):
            url = url.rstrip("/")
        return url or "/"

    def describe(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "methods": list(self.methods),
            "name": self.name,
            "handler": getattr(self.handler, "__qualname__", repr(self.handler)),
            "subdomain": self.subdomain,
            "middleware": [getattr(m, "__name__", repr(m)) for m in self.middleware],
            "summary": self.summary,
            "tags": list(self.tags),
            "security": bool(self.security),
        }


@dataclass
class WebSocketRoute:
    """A registered WebSocket handler (Milestone 5)."""

    path: str
    handler: Handler
    name: str | None = None
    auth: Callable[..., Any] | None = None
    _matcher: Route = field(init=False, repr=False)

    def __post_init__(self) -> None:
        # Reuse Route's path compilation/conversion for matching.
        self._matcher = Route(self.path, ("GET",), self.handler, name=self.name)

    def match_path(self, path: str) -> dict[str, Any] | None:
        return self._matcher.match_path(path)

    @property
    def param_types(self) -> dict[str, str]:
        return self._matcher.param_types


class Router:
    """Registry of routes with decorator helpers mirroring the brief:

    @router.get("/users/{id}")
    async def show_user(id: int):
        return {"user_id": id}
    """

    def __init__(
        self,
        prefix: str = "",
        *,
        middleware: tuple[RouteMiddleware, ...] | list[RouteMiddleware] = (),
        name_prefix: str = "",
        subdomain: str | None = None,
        _routes: list[Route] | None = None,
        _cache: dict[tuple[str, str, str], tuple[Route, dict[str, Any]]] | None = None,
        _websocket_routes: list[WebSocketRoute] | None = None,
    ) -> None:
        self.prefix = prefix.rstrip("/")
        self.middleware = tuple(middleware)
        self.name_prefix = name_prefix
        self.subdomain = subdomain
        self.routes: list[Route] = _routes if _routes is not None else []
        self.websocket_routes: list[WebSocketRoute] = (
            _websocket_routes if _websocket_routes is not None else []
        )
        self._cache = _cache if _cache is not None else {}
        # Set by Application: resolves a class/annotation to a service.
        self.dependency_resolver: Callable[[Any], Any] | None = None
        self.controller_factory: Callable[[type[Controller]], Controller] | None = None
        # Duck-typed MVC wiring: ``views`` is a view engine (set via
        # ``mvc(..., views=...)`` / ``resource(..., views=...)`` or by
        # the application) and ``app`` the owning Application.  Both are
        # injected onto controller instances per request; routing itself
        # never imports the MVC or core packages.
        self.views: Any = None
        self.app: Any = None

    # -- registration ------------------------------------------------------
    def add_route(
        self,
        path: str,
        handler: Handler,
        methods: tuple[str, ...] = ("GET",),
        name: str | None = None,
        *,
        middleware: tuple[RouteMiddleware, ...] | list[RouteMiddleware] = (),
        subdomain: str | None = None,
        constraints: dict[str, str] | None = None,
        binders: dict[str, Binder] | None = None,
        controller: type[Controller] | None = None,
        schema: Any = None,
        responses: dict[int, Any] | None = None,
        summary: str | None = None,
        description: str | None = None,
        tags: tuple[str, ...] | list[str] = (),
        security: bool | list[Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> Route:
        full_path = f"{self.prefix}{path}" if self.prefix else path
        if full_path != "/" and full_path.endswith("/"):
            full_path = full_path.rstrip("/")
        route_name = name or getattr(handler, "__name__", None)
        if route_name and self.name_prefix and not route_name.startswith(self.name_prefix):
            route_name = f"{self.name_prefix}{route_name}"
        route = Route(
            full_path,
            methods,
            handler,
            name=route_name,
            middleware=self.middleware + tuple(middleware),
            subdomain=subdomain if subdomain is not None else self.subdomain,
            constraints=constraints,
            binders=binders,
            controller=controller,
            schema=schema,
            responses=responses,
            summary=summary,
            description=description,
            tags=tuple(tags),
            security=security,
            metadata=dict(metadata or {}),
        )
        self.routes.append(route)
        self._cache.clear()
        return route

    def route(
        self,
        path: str,
        methods: tuple[str, ...] = ("GET",),
        name: str | None = None,
        **options: Any,
    ) -> Callable[[Handler], Handler]:
        def decorator(handler: Handler) -> Handler:
            self.add_route(path, handler, methods=methods, name=name, **options)
            return handler

        return decorator

    def get(
        self, path: str, name: str | None = None, **options: Any
    ) -> Callable[[Handler], Handler]:
        return self.route(path, ("GET", "HEAD"), name=name, **options)

    def post(
        self, path: str, name: str | None = None, **options: Any
    ) -> Callable[[Handler], Handler]:
        return self.route(path, ("POST",), name=name, **options)

    def put(
        self, path: str, name: str | None = None, **options: Any
    ) -> Callable[[Handler], Handler]:
        return self.route(path, ("PUT",), name=name, **options)

    def patch(
        self, path: str, name: str | None = None, **options: Any
    ) -> Callable[[Handler], Handler]:
        return self.route(path, ("PATCH",), name=name, **options)

    def delete(
        self, path: str, name: str | None = None, **options: Any
    ) -> Callable[[Handler], Handler]:
        return self.route(path, ("DELETE",), name=name, **options)

    def add_websocket(
        self,
        path: str,
        handler: Handler,
        name: str | None = None,
        *,
        auth: Callable[..., Any] | None = None,
    ) -> WebSocketRoute:
        """Register a WebSocket handler. ``auth`` is an optional hook
        ``async def auth(connection) -> bool`` (or sync); returning
        False rejects the handshake with close code 1008 before the
        handler runs. The hook may set ``connection.user``."""
        full_path = f"{self.prefix}{path}" if self.prefix else path
        if full_path != "/" and full_path.endswith("/"):
            full_path = full_path.rstrip("/")
        route_name = name or getattr(handler, "__name__", None)
        if route_name and self.name_prefix and not route_name.startswith(self.name_prefix):
            route_name = f"{self.name_prefix}{route_name}"
        route = WebSocketRoute(full_path, handler, name=route_name, auth=auth)
        self.websocket_routes.append(route)
        return route

    def websocket(
        self, path: str, name: str | None = None, **options: Any
    ) -> Callable[[Handler], Handler]:
        def decorator(handler: Handler) -> Handler:
            self.add_websocket(path, handler, name=name, **options)
            return handler

        return decorator

    def match_websocket(self, path: str) -> tuple[WebSocketRoute, dict[str, Any]] | None:
        for route in self.websocket_routes:
            params = route.match_path(path)
            if params is not None:
                return route, params
        return None

    async def dispatch_websocket(self, connection: WebSocketConnection) -> None:
        matched = self.match_websocket(connection.path)
        if matched is None:
            await connection.close(1008, "No WebSocket route for this path")
            return
        route, params = matched
        connection.path_params = params
        connection.scope["path_params"] = params
        if route.auth is not None:
            allowed = route.auth(connection)
            if inspect.isawaitable(allowed):
                allowed = await allowed
            if not allowed:
                await connection.close(1008, "Unauthorized")
                return
        try:
            result = route.handler(connection)
            if inspect.isawaitable(result):
                await result
        except WebSocketDisconnect:
            return

    def group(
        self,
        prefix: str = "",
        *,
        middleware: tuple[RouteMiddleware, ...] | list[RouteMiddleware] = (),
        name_prefix: str = "",
        subdomain: str | None = None,
    ) -> Router:
        """A sub-router sharing this router's routes, with its own prefix,
        shared middleware, name prefix and/or subdomain::

            api = app.group("/api", middleware=[auth], name_prefix="api.")

            @api.get("/users", name="users")  # GET /api/users, name api.users
            async def users(): ...
        """
        child = Router(
            prefix=f"{self.prefix}{prefix}",
            middleware=self.middleware + tuple(middleware),
            name_prefix=f"{self.name_prefix}{name_prefix}",
            subdomain=subdomain if subdomain is not None else self.subdomain,
            _routes=self.routes,
            _cache=self._cache,
            _websocket_routes=self.websocket_routes,
        )
        child.dependency_resolver = self.dependency_resolver
        child.controller_factory = self.controller_factory
        child.views = self.views
        child.app = self.app
        return child

    def include(self, other: Router, prefix: str = "") -> None:
        if self.views is None and getattr(other, "views", None) is not None:
            self.views = other.views
        for route in list(other.routes):
            self.add_route(
                f"{prefix}{route.path}",
                route.handler,
                route.methods,
                route.name,
                middleware=route.middleware,
                subdomain=route.subdomain,
                constraints=route.constraints,
                binders=route.binders,
                controller=route.controller,
                schema=route.schema,
                responses=route.responses,
                summary=route.summary,
                description=route.description,
                tags=route.tags,
                security=route.security,
                metadata=route.metadata,
            )
        for ws_route in list(other.websocket_routes):
            self.add_websocket(
                f"{prefix}{ws_route.path}", ws_route.handler, ws_route.name, auth=ws_route.auth
            )

    # -- controllers ---------------------------------------------------------
    def _attach_views(self, views: Any) -> None:
        """Remember a view engine and point it back at this router."""
        if views is None:
            return
        self.views = views
        if getattr(views, "router", None) is None:
            with contextlib.suppress(AttributeError):
                views.router = self

    def controller(
        self,
        prefix: str,
        controller_cls: type[Controller],
        *,
        name_prefix: str | None = None,
        middleware: tuple[RouteMiddleware, ...] | list[RouteMiddleware] = (),
        binders: dict[str, Binder] | None = None,
        views: Any = None,
    ) -> list[Route]:
        """Register every @action-marked method of a controller class.

        Per-action middleware declared on the controller (class
        ``middleware`` dict / ``__spanstack_middleware__`` on the
        method) runs inside ``middleware`` given here.
        """
        self._attach_views(views)
        base = name_prefix if name_prefix is not None else _default_name_prefix(controller_cls)
        routes = []
        for method_name, info in controller_actions(controller_cls).items():
            handler = getattr(controller_cls, method_name)
            routes.append(
                self.add_route(
                    f"{prefix}{info['path']}" or "/",
                    handler,
                    methods=info["methods"],
                    name=f"{base}{info['name'] or method_name}",
                    middleware=(
                        *middleware,
                        *controller_middleware(controller_cls, method_name, handler),
                    ),
                    binders=binders,
                    controller=controller_cls,
                )
            )
        return routes

    def mvc(
        self,
        prefix: str,
        controller_cls: type[Controller],
        *,
        views: Any = None,
        name_prefix: str | None = None,
        middleware: tuple[RouteMiddleware, ...] | list[RouteMiddleware] = (),
        binders: dict[str, Binder] | None = None,
    ) -> list[Route]:
        """Register an MVC controller's @action methods under ``prefix``.

        Like :meth:`controller`, plus view-engine wiring: ``views``
        becomes ``router.views`` (and ``views.router`` this router when
        unset), so actions can render through ``self.views``.
        """
        return self.controller(
            prefix,
            controller_cls,
            name_prefix=name_prefix,
            middleware=middleware,
            binders=binders,
            views=views,
        )

    def resource(
        self,
        path: str,
        controller_cls: type[Controller],
        *,
        name: str | None = None,
        param: str = "id",
        only: tuple[str, ...] | list[str] | None = None,
        except_: tuple[str, ...] | list[str] | None = None,
        middleware: tuple[RouteMiddleware, ...] | list[RouteMiddleware] = (),
        binders: dict[str, Binder] | None = None,
        web: bool = False,
        views: Any = None,
    ) -> list[Route]:
        """Register RESTful resource routes for a controller (§5.3/§5.4):

        GET       {path}          index    name.index
        POST      {path}          store    name.store
        GET       {path}/{param}  show     name.show
        PUT|PATCH {path}/{param}  update   name.update
        DELETE    {path}/{param}  destroy  name.destroy

        With ``web=True`` (MVC) the form actions are added and routes
        register in web order (``create`` before ``show``):

        GET       {path}              index    name.index
        GET       {path}/create       create   name.create
        POST      {path}              store    name.store
        GET       {path}/{param}      show     name.show
        GET       {path}/{param}/edit edit     name.edit
        PUT|PATCH {path}/{param}      update   name.update
        DELETE    {path}/{param}      destroy  name.destroy

        Only actions the controller actually defines are registered.
        Per-action middleware declared on the controller runs inside
        ``middleware`` given here.  ``binders`` maps a path parameter
        to a resolver callable ``(value, request) -> model``
        (route-model binding without an ORM); a binder returning None
        produces a 404.
        """
        self._attach_views(views)
        base = name or _default_name_prefix(controller_cls).rstrip(".")
        actions = WEB_RESOURCE_ROUTES if web else RESOURCE_ACTIONS
        routes = []
        for action_name, (methods, suffix) in actions.items():
            if only is not None and action_name not in only:
                continue
            if except_ is not None and action_name in except_:
                continue
            handler = getattr(controller_cls, action_name, None)
            if handler is None or not callable(handler):
                continue
            route_path = path + suffix.replace("{id}", "{" + param + ":int}")
            routes.append(
                self.add_route(
                    route_path,
                    handler,
                    methods=methods,
                    name=f"{base}.{action_name}",
                    middleware=(
                        *middleware,
                        *controller_middleware(controller_cls, action_name, handler),
                    ),
                    binders=binders,
                    controller=controller_cls,
                )
            )
        return routes

    # -- lookup --------------------------------------------------------------
    def url_for(self, _route_name: str, **params: Any) -> str:
        # ``_route_name`` so a route parameter may itself be called
        # ``name``: url_for("hello", name="ada").
        for route in self.routes:
            if route.name == _route_name:
                return route.build_url(**params)
        raise KeyError(f"No route named {_route_name!r}")

    def list_routes(self) -> list[dict[str, Any]]:
        return [route.describe() for route in self.routes]

    def _match(self, request: Request) -> tuple[Route, dict[str, Any]] | None:
        host = request.headers.get("host", "") or ""
        key = (request.method, request.path, host)
        cached = self._cache.get(key)
        if cached is not None:
            route, params = cached
            return route, dict(params)
        allowed: list[str] = []
        for route in self.routes:
            host_params = route.match_host(host)
            if host_params is None:
                continue
            matched_params = route.match_path(request.path)
            if matched_params is None:
                continue
            if request.method not in route.methods:
                allowed.extend(m for m in route.methods if m not in allowed)
                continue
            params = {**host_params, **matched_params}
            if len(self._cache) >= _CACHE_LIMIT:
                self._cache.clear()
            self._cache[key] = (route, dict(params))
            return route, params
        if allowed:
            raise HTTPException(
                405,
                "Method Not Allowed",
                headers={"allow": ", ".join(sorted(allowed))},
            )
        return None

    async def dispatch(self, request: Request) -> Response:
        matched = self._match(request)
        if matched is None:
            raise HTTPException(404, "Not Found")
        route, params = matched
        request.path_params = params
        params = await self._apply_binders(route, request, params)
        request.path_params = params

        async def endpoint(req: Request) -> Response:
            result = await self._call_handler(route, req, params)
            return coerce_response(result)

        handler: Callable[[Request], Awaitable[Response]] = endpoint
        for middleware in reversed(route.middleware):
            handler = _wrap_middleware(middleware, handler)
        return await handler(request)

    async def _apply_binders(
        self, route: Route, request: Request, params: dict[str, Any]
    ) -> dict[str, Any]:
        if not route.binders:
            return params
        bound = dict(params)
        for name, binder in route.binders.items():
            if name not in bound or bound[name] is None:
                continue
            result = binder(bound[name], request)
            if inspect.isawaitable(result):
                result = await result
            if result is None:
                raise HTTPException(404, "Not Found")
            bound[name] = result
        return bound

    async def _call_handler(self, route: Route, request: Request, params: dict[str, Any]) -> Any:
        handler = route.handler
        target: Any = handler
        if route.controller is not None:
            instance = self._make_controller(route.controller)
            instance.request = request
            instance.router = self
            instance.views = getattr(self, "views", None)
            instance.app = getattr(self, "app", None)
            target = getattr(instance, handler.__name__)
        signature = inspect.signature(target)
        try:
            hints = get_type_hints(target)
        except Exception:  # noqa: BLE001 - unresolved forward refs
            hints = {}
        kwargs: dict[str, Any] = {}
        for name, param in signature.parameters.items():
            annotation = hints.get(name, param.annotation)
            if name in params:
                kwargs[name] = params[name]
            elif name == "request" or annotation is Request:
                kwargs[name] = request
            elif self._is_injectable(param, annotation):
                kwargs[name] = self._resolve_dependency(annotation)
            elif param.default is inspect.Parameter.empty and param.kind not in (
                inspect.Parameter.VAR_POSITIONAL,
                inspect.Parameter.VAR_KEYWORD,
            ):
                raise HTTPException(500, f"Handler parameter {name!r} cannot be resolved")
        result = target(**kwargs)
        if inspect.isawaitable(result):
            result = await result
        return result

    def _make_controller(self, controller_cls: type[Controller]) -> Controller:
        if self.controller_factory is not None:
            return self.controller_factory(controller_cls)
        if self.dependency_resolver is not None:
            return self.dependency_resolver(controller_cls)  # type: ignore[no-any-return]
        return controller_cls()

    @staticmethod
    def _is_injectable(param: inspect.Parameter, annotation: Any = None) -> bool:
        if annotation is None:
            annotation = param.annotation
        return (
            isinstance(annotation, type)
            and annotation not in (str, int, float, bool, bytes, list, dict)
            and param.kind
            in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
        )

    def _resolve_dependency(self, annotation: type) -> Any:
        if self.dependency_resolver is not None:
            return self.dependency_resolver(annotation)
        return annotation()

    async def handle(self, request: Request) -> Response:
        """Dispatch, converting HTTPExceptions into error responses."""
        try:
            return await self.dispatch(request)
        except HTTPException as exc:
            return error_response(exc.status_code, exc.detail, exc.headers)


def _wrap_middleware(
    middleware: RouteMiddleware,
    nxt: Callable[[Request], Awaitable[Response]],
) -> Callable[[Request], Awaitable[Response]]:
    async def call(request: Request) -> Response:
        return await middleware(request, nxt)

    return call


def _default_name_prefix(controller_cls: type[Controller]) -> str:
    name = controller_cls.__name__
    if name.endswith("Controller"):
        name = name[: -len("Controller")]
    snake = re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()
    return f"{snake}."
