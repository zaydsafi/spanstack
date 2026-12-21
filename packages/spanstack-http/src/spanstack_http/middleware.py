# ASGI type aliases and the middleware interface.
from __future__ import annotations

from collections.abc import Awaitable, Callable, Coroutine, MutableMapping
from typing import Any, Protocol, runtime_checkable

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Coroutine[Any, Any, None]]


@runtime_checkable
class Middleware(Protocol):
    """Middleware wraps an ASGI app and returns a new ASGI app.

    Implementations are classes (or callables) constructed with the inner
    app as the first argument::

        class TimingMiddleware:
            def __init__(self, app): self.app = app
            async def __call__(self, scope, receive, send):
                await self.app(scope, receive, send)
    """

    def __init__(self, app: ASGIApp) -> None: ...

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None: ...
