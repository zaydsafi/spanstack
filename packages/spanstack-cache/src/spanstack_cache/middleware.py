# HTTP response cache middleware (ASGI, duck-typed: no spanstack-http dep).
#
# Caches GET 200 responses without Set-Cookie / Cache-Control: private,
# no-store or no-cache. Serves hits with `x-cache: HIT`, generates a strong
# quoted sha256 ETag (same format as spanstack_http.etag_for) and answers
# If-None-Match with 304.
from __future__ import annotations

import base64
import hashlib
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

from spanstack_cache.core import Cache

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


def etag_for(body: bytes) -> str:
    return '"' + hashlib.sha256(body).hexdigest() + '"'


class HttpCacheMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        cache: Cache | None = None,
        *,
        ttl: float = 60.0,
        vary_headers: tuple[str, ...] = (),
    ) -> None:
        self.app = app
        self.cache = cache or Cache()
        self.ttl = ttl
        self.vary_headers = tuple(h.lower() for h in vary_headers)

    def _key(self, scope: Scope) -> str:
        headers = {
            k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])
        }
        vary = "|".join(headers.get(h, "") for h in self.vary_headers)
        query = scope.get("query_string", b"").decode("latin-1")
        return f"http:{scope.get('method', 'GET')}:{scope.get('path', '/')}?{query}|{vary}"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http" or scope.get("method") != "GET":
            await self.app(scope, receive, send)
            return
        request_headers = {
            k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])
        }
        if "no-cache" in request_headers.get("cache-control", ""):
            await self.app(scope, receive, send)
            return
        key = self._key(scope)
        cached = self.cache.get(key)
        if cached is not None:
            body = base64.b64decode(cached["body"])
            etag = cached["etag"]
            if request_headers.get("if-none-match") in (etag, "*"):
                await send(
                    {
                        "type": "http.response.start",
                        "status": 304,
                        "headers": [(b"etag", etag.encode()), (b"x-cache", b"HIT")],
                    }
                )
                await send({"type": "http.response.body", "body": b""})
                return
            headers = [(k.encode("latin-1"), v.encode("latin-1")) for k, v in cached["headers"]]
            headers = [(k, v) for k, v in headers if k.lower() not in (b"x-cache", b"etag")]
            headers.append((b"etag", etag.encode()))
            headers.append((b"x-cache", b"HIT"))
            headers = [(k, v) for k, v in headers if k.lower() != b"content-length"] + [
                (b"content-length", str(len(body)).encode())
            ]
            await send(
                {"type": "http.response.start", "status": cached["status"], "headers": headers}
            )
            await send({"type": "http.response.body", "body": body})
            return

        captured: dict[str, Any] = {"status": 500, "headers": [], "body": bytearray()}

        async def capture_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                captured["status"] = int(message["status"])
                captured["headers"] = list(message.get("headers", []))
                headers = [(k, v) for k, v in captured["headers"] if k.lower() != b"x-cache"]
                headers.append((b"x-cache", b"MISS"))
                await send({**message, "headers": headers})
                return
            if message["type"] == "http.response.body":
                captured["body"] += message.get("body", b"")
            await send(message)

        await self.app(scope, receive, capture_send)

        headers_map = {
            k.decode("latin-1").lower(): v.decode("latin-1") for k, v in captured["headers"]
        }
        cache_control = headers_map.get("cache-control", "")
        cacheable = (
            captured["status"] == 200
            and "set-cookie" not in headers_map
            and not any(token in cache_control for token in ("private", "no-store", "no-cache"))
        )
        if cacheable:
            body = bytes(captured["body"])
            self.cache.set(
                key,
                {
                    "status": captured["status"],
                    "headers": [
                        [k.decode("latin-1"), v.decode("latin-1")] for k, v in captured["headers"]
                    ],
                    "body": base64.b64encode(body).decode("ascii"),
                    "etag": headers_map.get("etag") or etag_for(body),
                },
                ttl=self.ttl,
            )
