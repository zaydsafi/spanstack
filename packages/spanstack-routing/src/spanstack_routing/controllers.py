# Class-based controllers (brief §5.4) and API response helpers.
#
# A controller is instantiated per request (through the DI container when
# the application wires one up, so constructor injection works), gets the
# current request as ``self.request``, and its action methods receive path
# parameters, the request, and injected services by annotation — exactly
# like function handlers.
from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Any

from spanstack_http import JSONResponse, Request


def action(
    methods: tuple[str, ...] = ("GET",),
    path: str = "",
    name: str | None = None,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Mark a controller method as a routable action.

    Used with ``Router.controller(prefix, ControllerClass)``::

        class HomeController(Controller):
            @action(("GET",), "/")
            async def index(self): ...
    """

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        func.__spanstack_action__ = {  # type: ignore[attr-defined]
            "methods": tuple(m.upper() for m in methods),
            "path": path,
            "name": name,
        }
        return func

    return decorator


class Controller:
    """Base class for class-based controllers.

    The router sets ``request``, ``router``, ``views`` and ``app`` on the
    instance before the action runs (``views``/``app`` are duck-typed so
    routing does not depend on the MVC or core packages).  A class-level
    ``middleware`` dict maps action names (or ``"*"``) to route
    middleware; see :func:`controller_middleware`.
    """

    request: Request
    router: Any = None
    views: Any = None
    app: Any = None
    middleware: dict[str, Any] | list[Any] | tuple[Any, ...] = {}

    def __init__(self) -> None:
        # Set by the router before the action runs.
        self.request = None  # type: ignore[assignment]
        self.router = None
        self.views = None
        self.app = None


class ApiController(Controller):
    """Controller with JSON envelope + pagination helpers (§5.4/§5.7)."""

    def success(
        self,
        data: Any = None,
        status_code: int = 200,
        meta: dict[str, Any] | None = None,
    ) -> JSONResponse:
        body: dict[str, Any] = {"success": True, "data": data}
        if meta is not None:
            body["meta"] = meta
        return JSONResponse(body, status_code=status_code)

    def created(self, data: Any = None, meta: dict[str, Any] | None = None) -> JSONResponse:
        return self.success(data, status_code=201, meta=meta)

    def error(
        self,
        message: str,
        status_code: int = 400,
        errors: dict[str, Any] | None = None,
    ) -> JSONResponse:
        body: dict[str, Any] = {
            "success": False,
            "error": {"status": status_code, "message": message},
        }
        if errors is not None:
            body["errors"] = errors
        return JSONResponse(body, status_code=status_code)

    def paginate(
        self,
        items: list[Any],
        *,
        page: int | None = None,
        per_page: int | None = None,
        request: Request | None = None,
    ) -> JSONResponse:
        """Paginate a list into the standard envelope.

        Page/per-page default to the ``page``/``per_page`` query params of
        the current request (page=1, per_page=20, per_page capped at 100).
        """
        req = request or self.request
        query = req.query_params if req is not None else {}
        page = max(1, page if page is not None else _int_or(query.get("page"), 1))
        per_page = per_page if per_page is not None else _int_or(query.get("per_page"), 20)
        per_page = min(100, max(1, per_page))
        total = len(items)
        pages = (total + per_page - 1) // per_page if total else 0
        start = (page - 1) * per_page
        return self.success(
            items[start : start + per_page],
            meta={
                "page": page,
                "per_page": per_page,
                "total": total,
                "pages": pages,
                "has_next": page < pages,
                "has_previous": page > 1,
            },
        )


def _int_or(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


RESOURCE_ACTIONS: dict[str, tuple[tuple[str, ...], str]] = {
    # action -> (methods, path suffix) ; "{id}" replaced by the param name
    "index": (("GET", "HEAD"), ""),
    "store": (("POST",), ""),
    "show": (("GET", "HEAD"), "/{id}"),
    "update": (("PUT", "PATCH"), "/{id}"),
    "destroy": (("DELETE",), "/{id}"),
}

# Web (MVC) resource actions, in registration order.  ``create``/``edit``
# are the form-display actions the API resource does not have; ``create``
# is registered before ``show`` so ``{path}/create`` is never captured
# as an id.
WEB_RESOURCE_ACTIONS: tuple[str, ...] = (
    "index",
    "create",
    "store",
    "show",
    "edit",
    "update",
    "destroy",
)

WEB_RESOURCE_ROUTES: dict[str, tuple[tuple[str, ...], str]] = {
    "index": (("GET", "HEAD"), ""),
    "create": (("GET", "HEAD"), "/create"),
    "store": (("POST",), ""),
    "show": (("GET", "HEAD"), "/{id}"),
    "edit": (("GET", "HEAD"), "/{id}/edit"),
    "update": (("PUT", "PATCH"), "/{id}"),
    "destroy": (("DELETE",), "/{id}"),
}


def _as_middleware_tuple(value: Any) -> tuple[Any, ...]:
    if value is None:
        return ()
    if isinstance(value, (list, tuple)):
        return tuple(value)
    return (value,)


def controller_middleware(
    controller_cls: type[Controller],
    action_name: str,
    handler: Any = None,
) -> tuple[Any, ...]:
    """Per-action middleware declared on a controller, outermost first.

    Sources, in order: the class attribute ``middleware`` dict entry
    ``"*"``, its entry for ``action_name``, then any
    ``__spanstack_middleware__`` set on the method itself (e.g. by
    ``spanstack_mvc.middleware``).  The class attribute may also be a
    plain list/tuple/callable, applied to every action.
    """
    declared = getattr(controller_cls, "middleware", None)
    collected: list[Any] = []
    if isinstance(declared, dict):
        collected.extend(_as_middleware_tuple(declared.get("*")))
        if action_name != "*":
            collected.extend(_as_middleware_tuple(declared.get(action_name)))
    else:
        collected.extend(_as_middleware_tuple(declared))
    if handler is None:
        handler = getattr(controller_cls, action_name, None)
    collected.extend(_as_middleware_tuple(getattr(handler, "__spanstack_middleware__", None)))
    return tuple(collected)


def controller_actions(controller_cls: type[Controller]) -> dict[str, dict[str, Any]]:
    """Return {method_name: action-info} for @action-marked methods."""
    found: dict[str, dict[str, Any]] = {}
    for name, member in inspect.getmembers(controller_cls, predicate=inspect.isfunction):
        info = getattr(member, "__spanstack_action__", None)
        if info is not None:
            found[name] = info
    return found
