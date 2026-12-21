"""ASGI middleware: capture unhandled exceptions, then re-raise them.

The exception always propagates (your framework's error handling still runs);
this only records it, with method/path/scheme as context. Non-HTTP scopes
(lifespan) pass through untouched.
"""

from __future__ import annotations

import sys
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

from .tracker import ErrorTracker

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


class ErrorCaptureMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        tracker: ErrorTracker,
        *,
        capture_websocket: bool = True,
    ) -> None:
        self.app = app
        self.tracker = tracker
        self.capture_websocket = capture_websocket

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        kind = scope.get("type")
        if kind == "lifespan" or (kind == "websocket" and not self.capture_websocket):
            await self.app(scope, receive, send)
            return
        try:
            await self.app(scope, receive, send)
        except Exception:
            exc_info = sys.exc_info()
            if exc_info[0] is not None and exc_info[1] is not None:
                self.tracker.capture_exception(
                    exc_info=(exc_info[0], exc_info[1], exc_info[2]),
                    context={
                        "asgi": {
                            "type": kind,
                            "method": scope.get("method"),
                            "path": scope.get("path"),
                            "scheme": scope.get("scheme"),
                        }
                    },
                )
            raise
