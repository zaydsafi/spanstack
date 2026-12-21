"""Web routing facade: ``Route`` wraps a router with MVC conveniences.

views = ViewEngine("app/views")
route = Route(app.router, views=views)
route.resource("/posts", PostController, name="posts")
route.view("/about", "pages/about", {"title": "About"}, name="about")

@route.get("/health", name="health")
async def health(): ...
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Mapping
from typing import Any

from spanstack_http import HTMLResponse
from spanstack_routing import Router

from spanstack_mvc.view import ViewEngine

__all__ = ["Route", "attach_views", "register_mvc", "register_resource"]


def attach_views(router: Router, engine: Any) -> Any:
    """Attach a view engine to a router (and point it back). Returns it."""
    router.views = engine
    if getattr(engine, "router", None) is None:
        with contextlib.suppress(AttributeError):
            engine.router = router
    return engine


def register_mvc(
    router: Router,
    prefix: str,
    controller: type,
    views: Any = None,
    *,
    name_prefix: str | None = None,
    middleware: tuple[Any, ...] | list[Any] = (),
    binders: dict[str, Any] | None = None,
) -> list[Any]:
    """Register a controller's @action methods under ``prefix``."""
    if views is not None:
        attach_views(router, views)
    return router.mvc(
        prefix,
        controller,
        views=views if views is not None else getattr(router, "views", None),
        name_prefix=name_prefix,
        middleware=middleware,
        binders=binders,
    )


def register_resource(
    router: Router,
    path: str,
    controller: type,
    views: Any = None,
    *,
    web: bool = True,
    name: str | None = None,
    param: str = "id",
    only: tuple[str, ...] | list[str] | None = None,
    except_: tuple[str, ...] | list[str] | None = None,
    middleware: tuple[Any, ...] | list[Any] = (),
    binders: dict[str, Any] | None = None,
) -> list[Any]:
    """Register resource routes; web (MVC) actions by default."""
    if views is not None:
        attach_views(router, views)
    return router.resource(
        path,
        controller,
        name=name,
        param=param,
        only=only,
        except_=except_,
        middleware=middleware,
        binders=binders,
        web=web,
        views=views if views is not None else getattr(router, "views", None),
    )


class Route:
    """Facade over a :class:`spanstack_routing.Router` for web routes."""

    def __init__(
        self,
        router: Router | None = None,
        views: Any = None,
        *,
        app: Any = None,
    ) -> None:
        if router is None and app is not None:
            router = app.router
        self.router: Router = router if router is not None else Router()
        self.app = app
        if app is not None and getattr(self.router, "app", None) is None:
            self.router.app = app
        self.views = views
        if views is not None:
            attach_views(self.router, views)
            if app is not None and getattr(app, "views", None) is None:
                app.views = views
        elif getattr(self.router, "views", None) is not None:
            self.views = self.router.views

    # -- verb routes (decorator or direct) --------------------------------------
    def _verb(
        self,
        method: str,
        path: str,
        handler: Callable[..., Any] | None,
        name: str | None,
        options: dict[str, Any],
    ) -> Any:
        decorator = getattr(self.router, method)(path, name=name, **options)
        if handler is None:
            return decorator
        decorator(handler)
        return handler

    def get(
        self,
        path: str,
        handler: Callable[..., Any] | None = None,
        name: str | None = None,
        **options: Any,
    ) -> Any:
        return self._verb("get", path, handler, name, options)

    def post(
        self,
        path: str,
        handler: Callable[..., Any] | None = None,
        name: str | None = None,
        **options: Any,
    ) -> Any:
        return self._verb("post", path, handler, name, options)

    def put(
        self,
        path: str,
        handler: Callable[..., Any] | None = None,
        name: str | None = None,
        **options: Any,
    ) -> Any:
        return self._verb("put", path, handler, name, options)

    def patch(
        self,
        path: str,
        handler: Callable[..., Any] | None = None,
        name: str | None = None,
        **options: Any,
    ) -> Any:
        return self._verb("patch", path, handler, name, options)

    def delete(
        self,
        path: str,
        handler: Callable[..., Any] | None = None,
        name: str | None = None,
        **options: Any,
    ) -> Any:
        return self._verb("delete", path, handler, name, options)

    # -- MVC registration ----------------------------------------------------------
    def view(
        self,
        path: str,
        template: str,
        data: Mapping[str, Any] | Callable[..., Mapping[str, Any]] | None = None,
        name: str | None = None,
        *,
        status: int = 200,
        middleware: tuple[Any, ...] | list[Any] = (),
    ) -> Any:
        """Register a GET route that renders ``template``.

        ``data`` is a context dict or a callable ``(request) -> dict``
        (zero-argument callables also work).  The route name defaults
        to the template name with dots (``pages/about`` -> ``pages.about``).
        """
        engine = self.views or getattr(self.router, "views", None)
        if engine is None:
            engine = ViewEngine(router=self.router)
            self.views = attach_views(self.router, engine)

        async def view_handler(request: Any) -> HTMLResponse:
            context: Mapping[str, Any] = {}
            if callable(data):
                try:
                    context = data(request)
                except TypeError:
                    context = data()  # type: ignore[operator]
            elif data is not None:
                context = data
            return engine.render_response(template, context, request=request, status=status)

        route_name = name or template.removesuffix(".spans").strip("/").replace("/", ".")
        return self.router.add_route(
            path,
            view_handler,
            methods=("GET", "HEAD"),
            name=route_name,
            middleware=middleware,
        )

    def resource(
        self,
        path: str,
        controller: type,
        name: str | None = None,
        *,
        only: tuple[str, ...] | list[str] | None = None,
        except_: tuple[str, ...] | list[str] | None = None,
        api: bool = False,
        views: Any = None,
        param: str = "id",
        middleware: tuple[Any, ...] | list[Any] = (),
        binders: dict[str, Any] | None = None,
    ) -> list[Any]:
        """Web resource routes (``api=True`` for the API action set)."""
        return register_resource(
            self.router,
            path,
            controller,
            views=views if views is not None else self.views,
            web=not api,
            name=name,
            param=param,
            only=only,
            except_=except_,
            middleware=middleware,
            binders=binders,
        )

    def mvc(
        self,
        prefix: str,
        controller: type,
        views: Any = None,
        *,
        name_prefix: str | None = None,
        middleware: tuple[Any, ...] | list[Any] = (),
        binders: dict[str, Any] | None = None,
    ) -> list[Any]:
        """Register a controller's @action methods under ``prefix``."""
        return register_mvc(
            self.router,
            prefix,
            controller,
            views=views if views is not None else self.views,
            name_prefix=name_prefix,
            middleware=middleware,
            binders=binders,
        )

    def controller(self, prefix: str, controller: type, **options: Any) -> list[Any]:
        return self.mvc(prefix, controller, **options)

    def url(self, _route_name: str, **params: Any) -> str:
        """URL for a named route (``router.url_for``).

        The route name is positional so a route parameter may itself
        be called ``name``: ``route.url("hello", name="ada")``.
        """
        converted = {
            key: value.get_route_key() if callable(getattr(value, "get_route_key", None)) else value
            for key, value in params.items()
        }
        return self.router.url_for(_route_name, **converted)
