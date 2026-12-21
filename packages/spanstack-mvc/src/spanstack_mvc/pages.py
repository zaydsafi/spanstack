"""Shipped pages: welcome, error and auth views bundled with the package.

The ``.spans`` files live in ``spanstack_mvc/views/`` and are the
ViewEngine's last-resort origin, so an application's own
``welcome.spans``/``errors/404.spans``/... overrides them.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from spanstack_http import HTMLResponse
from spanstack_http.response import STATUS_TEXT

from spanstack_mvc.view import ViewEngine

__all__ = ["auth_page", "default_engine", "error_page", "welcome_page"]


def default_engine(
    router: Any = None,
    views_dir: str | Path | None = None,
    templates: Mapping[str, str] | None = None,
    **kwargs: Any,
) -> ViewEngine:
    """A ViewEngine that can render the shipped pages (and user views
    from ``views_dir``/``templates`` when given)."""
    return ViewEngine(views_dir=views_dir, templates=templates, router=router, **kwargs)


def _engine(engine: ViewEngine | None, router: Any = None) -> ViewEngine:
    return engine if engine is not None else default_engine(router=router)


def welcome_page(
    app_name: str = "Spanstack",
    *,
    request: Any = None,
    engine: ViewEngine | None = None,
    router: Any = None,
    **context: Any,
) -> HTMLResponse:
    """The shipped welcome page."""
    return _engine(engine, router).render_response(
        "welcome", {"app_name": app_name, **context}, request=request
    )


def error_page(
    status: int = 500,
    message: str | None = None,
    *,
    request: Any = None,
    engine: ViewEngine | None = None,
    router: Any = None,
    **context: Any,
) -> HTMLResponse:
    """The shipped error page for ``status`` (404/500 have dedicated
    views; other statuses reuse the 500 view with their own code)."""
    view_engine = _engine(engine, router)
    name = f"errors/{status}" if view_engine.exists(f"errors/{status}") else "errors/500"
    return view_engine.render_response(
        name,
        {
            "status": status,
            "status_text": STATUS_TEXT.get(status, "Error"),
            "message": message or STATUS_TEXT.get(status, "Error"),
            **context,
        },
        request=request,
        status=status,
    )


def auth_page(
    kind: str = "login",
    *,
    request: Any = None,
    engine: ViewEngine | None = None,
    router: Any = None,
    status: int = 200,
    **context: Any,
) -> HTMLResponse:
    """The shipped auth page: ``auth_page("login")`` or ``("register")``."""
    if kind not in ("login", "register"):
        raise ValueError(f"auth_page kind must be 'login' or 'register', got {kind!r}")
    return _engine(engine, router).render_response(
        f"auth/{kind}", context, request=request, status=status
    )
