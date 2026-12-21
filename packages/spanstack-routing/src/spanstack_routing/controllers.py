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
    """Base class for class-based controllers."""

    request: Request

    def __init__(self) -> None:
        # Set by the router before the action runs.
        self.request = None  # type: ignore[assignment]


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


def controller_actions(controller_cls: type[Controller]) -> dict[str, dict[str, Any]]:
    """Return {method_name: action-info} for @action-marked methods."""
    found: dict[str, dict[str, Any]] = {}
    for name, member in inspect.getmembers(controller_cls, predicate=inspect.isfunction):
        info = getattr(member, "__spanstack_action__", None)
        if info is not None:
            found[name] = info
    return found
