"""MVC controllers: view/json/redirect/validate helpers on top of the
routing controller.

The router instantiates the controller per request (through the DI
container when the application wires one, so constructor injection
works) and injects ``request``, ``router``, ``views`` and ``app``.
Per-action middleware is declared either as a class attribute::

    class PostController(Controller):
        middleware = {"*": [require_auth], "store": [throttle]}

or per method with the :func:`middleware` decorator.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import urlparse

from spanstack_http import HTMLResponse, HTTPException, JSONResponse, RedirectResponse
from spanstack_http.response import STATUS_TEXT
from spanstack_routing import WEB_RESOURCE_ACTIONS
from spanstack_routing import Controller as _RoutingController
from spanstack_validation import Field, Schema, validate_request

from spanstack_mvc.model import parse_rules

__all__ = ["WEB_RESOURCE_ACTIONS", "Controller", "middleware"]


def middleware(*middlewares: Any) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Attach route middleware to one controller action::

        @middleware(require_auth)
        async def store(self): ...

    Stacking the decorator accumulates middleware, outermost first
    in top-to-bottom declaration order.
    """

    flat: list[Any] = []
    for item in middlewares:
        if isinstance(item, (list, tuple)):
            flat.extend(item)
        else:
            flat.append(item)

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        existing = getattr(func, "__spanstack_middleware__", ())
        func.__spanstack_middleware__ = (*flat, *existing)  # type: ignore[attr-defined]
        return func

    return decorator


class Controller(_RoutingController):
    """Base class for MVC controllers."""

    # Injected by the router before the action runs.
    views: Any = None
    router: Any = None
    app: Any = None
    middleware: dict[str, Any] = {}

    def _engine(self) -> Any:
        engine = getattr(self, "views", None)
        if engine is None and getattr(self, "app", None) is not None:
            engine = getattr(self.app, "views", None)
        if engine is None and getattr(self, "router", None) is not None:
            engine = getattr(self.router, "views", None)
        if engine is None:
            from spanstack_mvc.pages import default_engine

            engine = default_engine(router=getattr(self, "router", None))
            self.views = engine
        elif getattr(engine, "router", None) is None and getattr(self, "router", None) is not None:
            with contextlib.suppress(AttributeError):
                engine.router = self.router
        return engine

    # -- responses -------------------------------------------------------------
    def view(
        self,
        name: str,
        context: Mapping[str, Any] | None = None,
        status: int = 200,
        **kwargs: Any,
    ) -> HTMLResponse:
        """Render view ``name`` as an HTML response."""
        return self._engine().render_response(
            name, context, request=getattr(self, "request", None), status=status, **kwargs
        )

    def json(
        self,
        data: Any = None,
        status: int = 200,
        headers: dict[str, str] | None = None,
    ) -> JSONResponse:
        """JSON response; models (``to_dict``) serialize as dicts."""
        return JSONResponse(self._jsonable(data), status_code=status, headers=headers)

    @classmethod
    def _jsonable(cls, data: Any) -> Any:
        if isinstance(data, (list, tuple)):
            return [cls._jsonable(item) for item in data]
        if isinstance(data, Mapping):
            return {key: cls._jsonable(value) for key, value in data.items()}
        to_dict = getattr(data, "to_dict", None)
        if callable(to_dict):
            return to_dict()
        return data

    def redirect(self, url_or_name: str, *, status: int = 302, **params: Any) -> RedirectResponse:
        """Redirect to a URL/path, or to a named route with ``params``."""
        target = str(url_or_name)
        if not target.startswith(("/", "http://", "https://", "#")):
            router = getattr(self, "router", None)
            if router is None and getattr(self, "app", None) is not None:
                router = getattr(self.app, "router", None)
            converted = {
                key: value.get_route_key()
                if callable(getattr(value, "get_route_key", None))
                else value
                for key, value in params.items()
            }
            if router is not None and hasattr(router, "url_for"):
                try:
                    target = str(router.url_for(target, **converted))
                except KeyError:
                    target = "/" + target.lstrip("/")
            else:
                target = "/" + target.lstrip("/")
        return RedirectResponse(target, status_code=status)

    def back(self, fallback: str = "/", *, status: int = 302) -> RedirectResponse:
        """Redirect back to the referer (same-site only), else ``fallback``."""
        request = getattr(self, "request", None)
        referer = None
        if request is not None:
            headers = getattr(request, "headers", None)
            if headers is not None:
                referer = headers.get("referer") or headers.get("referrer")
        if referer:
            parsed = urlparse(referer)
            host = getattr(request, "host", None)
            if not parsed.netloc or (host and parsed.netloc == host):
                target = parsed.path or "/"
                if parsed.query:
                    target = f"{target}?{parsed.query}"
                return RedirectResponse(target, status_code=status)
        return RedirectResponse(fallback, status_code=status)

    def abort(self, status: int, message: str | None = None) -> Any:
        """Raise an HTTP error (converted to an error response upstream)."""
        raise HTTPException(status, message or STATUS_TEXT.get(status, "Error"))

    # -- validation ---------------------------------------------------------------
    async def validate(
        self,
        schema_or_rules: Schema | Mapping[str, str | Field],
        data: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Validate request data (or explicit ``data``) and return cleaned.

        ``schema_or_rules`` is a validation Schema, a dict of validation
        Fields, or a dict of string rules (``{"title": "required|min:3"}``,
        e.g. ``Post.rules``).  Raises ``ValidationError`` (-> 422).
        """
        schema = parse_rules(schema_or_rules)
        if data is not None:
            return await schema.validate_async(data)
        request = getattr(self, "request", None)
        if request is None:
            raise RuntimeError("validate() needs a request or explicit data")
        return await validate_request(request, schema)

    def validate_data(
        self,
        schema_or_rules: Schema | Mapping[str, str | Field],
        data: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Synchronous variant of :meth:`validate` for explicit data."""
        return parse_rules(schema_or_rules).validate(data)
