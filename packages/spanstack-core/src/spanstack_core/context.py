# Application/request context (brief §5.1) via contextvars, so concurrent
# async requests each see their own application and request.
from __future__ import annotations

from contextvars import ContextVar, Token
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from spanstack_http import Request

    from spanstack_core.application import Application

_current_app: ContextVar[Application | None] = ContextVar("spanstack_current_app", default=None)
_current_request: ContextVar[Request | None] = ContextVar("spanstack_current_request", default=None)


def get_current_app() -> Application | None:
    return _current_app.get()


def get_current_request() -> Request | None:
    return _current_request.get()


def _set_current_app(app: Application) -> Token[Any]:
    return _current_app.set(app)


def _reset_current_app(token: Token[Any]) -> None:
    _current_app.reset(token)


def _set_current_request(request: Request) -> Token[Any]:
    return _current_request.set(request)


def _reset_current_request(token: Token[Any]) -> None:
    _current_request.reset(token)
