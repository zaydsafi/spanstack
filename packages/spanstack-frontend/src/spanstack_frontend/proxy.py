# Development reverse proxy (Milestone 5).
#
# Forwards /api (and configurable prefixes) from a frontend dev
# server origin to the Spanstack backend, so browser code can use
# same-origin relative URLs in development. HTTP only: WebSocket
# upgrade proxying is NOT implemented (stdlib http.client cannot
# relay upgrades); connect WebSockets directly to the backend origin
# in development, or use a real reverse proxy in production. A
# websocket scope reaching this proxy is closed with code 1011.
from __future__ import annotations

import asyncio
import http.client
from typing import Any
from urllib.parse import urlsplit

from spanstack_http.middleware import ASGIApp, Message, Receive, Scope, Send

_HOP_BY_HOP = {
    "host",
    "content-length",
    "connection",
    "keep-alive",
    "transfer-encoding",
    "upgrade",
    "proxy-connection",
}


class DevProxy:
    """ASGI app/middleware proxying matching prefixes to a backend.

    proxy = DevProxy("http://127.0.0.1:8000", prefixes=("/api",))
    # as middleware around another app:
    app = DevProxy("http://127.0.0.1:8000", app=frontend_app)
    """

    def __init__(
        self,
        backend_url: str,
        *,
        prefixes: tuple[str, ...] = ("/api", "/ws"),
        app: ASGIApp | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.backend_url = backend_url.rstrip("/")
        self.prefixes = tuple(p.rstrip("/") or "/" for p in prefixes)
        self.app = app
        self.timeout = timeout

    def _matches(self, path: str) -> bool:
        return any(path == prefix or path.startswith(prefix + "/") for prefix in self.prefixes)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = str(scope.get("path", "/"))
        if scope.get("type") == "websocket" and self._matches(path):
            await send({"type": "websocket.close", "code": 1011, "reason": "proxy: ws unsupported"})
            return
        if scope.get("type") != "http" or not self._matches(path):
            if self.app is not None:
                await self.app(scope, receive, send)
                return
            await self._send_json(send, 404, "Not Found (dev proxy: no matching prefix)")
            return
        body = await self._read_body(receive)
        try:
            status, headers, payload = await asyncio.to_thread(self._forward, scope, body)
        except OSError as exc:
            await self._send_json(send, 502, f"Dev proxy cannot reach backend: {exc}")
            return
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": payload})

    @staticmethod
    async def _read_body(receive: Receive) -> bytes:
        chunks: list[bytes] = []
        while True:
            message: Message = await receive()
            if message["type"] == "http.request":
                chunks.append(message.get("body", b""))
                if not message.get("more_body", False):
                    break
            elif message["type"] == "http.disconnect":
                break
        return b"".join(chunks)

    @staticmethod
    async def _send_json(send: Send, status: int, message: str) -> None:
        import json

        payload = json.dumps(
            {"success": False, "error": {"status": status, "message": message}}
        ).encode()
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(payload)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": payload})

    def _forward(self, scope: Scope, body: bytes) -> tuple[int, list[tuple[bytes, bytes]], bytes]:
        split = urlsplit(self.backend_url)
        path = str(scope.get("path", "/"))
        query = scope.get("query_string", b"")
        query_text = query.decode("latin-1") if isinstance(query, bytes) else str(query)
        target = path + (f"?{query_text}" if query_text else "")
        headers: dict[str, str] = {}
        for key, value in scope.get("headers", []):
            name = key.decode("latin-1").lower()
            if name not in _HOP_BY_HOP:
                headers[name] = value.decode("latin-1")
        headers["x-forwarded-host"] = str(scope.get("server", ("", ""))[0])
        headers["x-forwarded-proto"] = str(scope.get("scheme", "http"))
        connection_cls = (
            http.client.HTTPSConnection if split.scheme == "https" else http.client.HTTPConnection
        )
        connection = connection_cls(split.hostname or "127.0.0.1", split.port, timeout=self.timeout)
        try:
            connection.request(
                str(scope.get("method", "GET")), target, body=body or None, headers=headers
            )
            response = connection.getresponse()
            payload = response.read()
            response_headers = [
                (name.lower().encode("latin-1"), value.encode("latin-1"))
                for name, value in response.getheaders()
                if name.lower() not in _HOP_BY_HOP
            ]
            response_headers.append((b"content-length", str(len(payload)).encode()))
            return response.status, response_headers, payload
        finally:
            connection.close()


def dev_proxy(backend_url: str, **kwargs: Any) -> DevProxy:
    return DevProxy(backend_url, **kwargs)
