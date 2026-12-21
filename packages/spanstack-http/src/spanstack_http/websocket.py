# WebSocket support over ASGI scopes (Milestone 5).
#
# A handler receives a WebSocketConnection wrapping the ASGI
# receive/send callables. The bundled dev server speaks RFC 6455
# itself (see spanstack_cli.devserver); under any other ASGI server the
# server owns framing and this layer only sees ASGI messages.
from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any
from urllib.parse import parse_qsl

from spanstack_http.middleware import Receive, Scope, Send
from spanstack_http.request import Headers

# RFC 6455 close codes, named for handler code.
WS_CLOSE_NORMAL = 1000
WS_CLOSE_GOING_AWAY = 1001
WS_CLOSE_PROTOCOL_ERROR = 1002
WS_CLOSE_UNSUPPORTED_DATA = 1003
WS_CLOSE_POLICY_VIOLATION = 1008
WS_CLOSE_MESSAGE_TOO_BIG = 1009
WS_CLOSE_INTERNAL_ERROR = 1011


class WebSocketDisconnect(Exception):
    """Raised by receive_* when the client disconnects."""

    def __init__(self, code: int = WS_CLOSE_NORMAL) -> None:
        self.code = code
        super().__init__(f"WebSocket disconnected (code {code})")


class WebSocketConnection:
    """One WebSocket connection.

    Typical handler::

        @app.websocket("/ws")
        async def echo(ws):
            await ws.accept()
            while True:
                await ws.send_text(await ws.receive_text())

    ``accept()`` must be called before sending (it consumes the ASGI
    ``websocket.connect`` message). ``close(code)`` before ``accept()``
    rejects the handshake with that code (e.g. 1008 for auth failures).
    """

    def __init__(self, scope: Scope, receive: Receive, send: Send) -> None:
        self.scope = scope
        self._receive = receive
        self._send = send
        self.path: str = scope.get("path", "/")
        self.headers = Headers(scope.get("headers", []))
        self.path_params: dict[str, Any] = scope.get("path_params", {}) or {}
        raw_state = scope.get("state")
        self.state: dict[str, Any] = raw_state if isinstance(raw_state, dict) else {}
        scope["state"] = self.state
        self.accepted = False
        self.closed = False
        self.close_code: int | None = None
        self._connect_consumed = False
        # Set by auth hooks / handlers; free-form.
        self.user: Any = None

    @property
    def query_string(self) -> str:
        raw = self.scope.get("query_string", b"")
        return raw.decode("latin-1") if isinstance(raw, bytes) else str(raw)

    @property
    def query_params(self) -> dict[str, str]:
        return dict(parse_qsl(self.query_string, keep_blank_values=True))

    @property
    def cookies(self) -> dict[str, str]:
        from http.cookies import SimpleCookie

        jar: SimpleCookie = SimpleCookie()
        header = self.headers.get("cookie")
        if header:
            jar.load(header)
        return {key: morsel.value for key, morsel in jar.items()}

    @property
    def client(self) -> tuple[str, int] | None:
        client = self.scope.get("client")
        return tuple(client) if client else None

    async def _consume_connect(self) -> None:
        if self._connect_consumed:
            return
        self._connect_consumed = True
        message = await self._receive()
        if message["type"] == "websocket.disconnect":
            self.closed = True
            self.close_code = int(message.get("code", WS_CLOSE_NORMAL))
            raise WebSocketDisconnect(self.close_code)

    async def accept(self, subprotocol: str | None = None) -> None:
        await self._consume_connect()
        if self.accepted:
            return
        message: dict[str, Any] = {"type": "websocket.accept"}
        if subprotocol:
            message["subprotocol"] = subprotocol
        await self._send(message)
        self.accepted = True

    async def close(self, code: int = WS_CLOSE_NORMAL, reason: str = "") -> None:
        if self.closed:
            return
        self.closed = True
        self.close_code = code
        await self._send({"type": "websocket.close", "code": code, "reason": reason})

    async def send_text(self, data: str) -> None:
        await self._send({"type": "websocket.send", "text": data})

    async def send_bytes(self, data: bytes) -> None:
        await self._send({"type": "websocket.send", "bytes": data})

    async def send_json(self, data: Any) -> None:
        await self.send_text(json.dumps(data, ensure_ascii=False, default=str))

    async def receive(self) -> dict[str, Any]:
        """Next raw ASGI message; raises WebSocketDisconnect on close."""
        await self._consume_connect()
        message = await self._receive()
        if message["type"] == "websocket.disconnect":
            self.closed = True
            self.close_code = int(message.get("code", WS_CLOSE_NORMAL))
            raise WebSocketDisconnect(self.close_code)
        return dict(message)

    async def receive_text(self) -> str:
        message = await self.receive()
        if message.get("text") is not None:
            return str(message["text"])
        raw = message.get("bytes") or b""
        return bytes(raw).decode("utf-8", errors="replace")

    async def receive_bytes(self) -> bytes:
        message = await self.receive()
        if message.get("bytes") is not None:
            return bytes(message["bytes"])
        return str(message.get("text") or "").encode("utf-8")

    async def receive_json(self) -> Any:
        return json.loads(await self.receive_text())


class Hub:
    """Connection registry with named rooms and broadcast.

        hub = Hub()

        @app.websocket("/ws/{room}")
        async def chat(ws):
            await ws.accept()
            hub.join(ws.path_params["room"], ws)
            try:
                while True:
                    await hub.broadcast(ws.path_params["room"], await ws.receive_text())
            except WebSocketDisconnect:
                hub.leave(ws.path_params["room"], ws)

    Broadcast failures (dead connections) prune the connection instead
    of failing the whole broadcast.
    """

    def __init__(self) -> None:
        self._rooms: dict[str, set[WebSocketConnection]] = {}
        self._connections: set[WebSocketConnection] = set()

    def join(self, room: str, connection: WebSocketConnection) -> None:
        self._rooms.setdefault(room, set()).add(connection)
        self._connections.add(connection)

    def leave(self, room: str, connection: WebSocketConnection) -> None:
        members = self._rooms.get(room)
        if members is not None:
            members.discard(connection)
            if not members:
                self._rooms.pop(room, None)
        if not any(connection in m for m in self._rooms.values()):
            self._connections.discard(connection)

    def disconnect(self, connection: WebSocketConnection) -> None:
        for room in list(self._rooms):
            self.leave(room, connection)
        self._connections.discard(connection)

    def rooms(self) -> list[str]:
        return sorted(self._rooms)

    def members(self, room: str) -> list[WebSocketConnection]:
        return list(self._rooms.get(room, ()))

    def __len__(self) -> int:
        return len(self._connections)

    async def broadcast(
        self,
        room: str,
        data: str | bytes | dict[str, Any],
        *,
        exclude: Iterable[WebSocketConnection] = (),
    ) -> int:
        """Send ``data`` to every member of ``room``; returns deliveries."""
        skipped = set(exclude)
        delivered = 0
        for connection in list(self._rooms.get(room, ())):
            if connection in skipped:
                continue
            try:
                if isinstance(data, dict):
                    await connection.send_json(data)
                elif isinstance(data, bytes):
                    await connection.send_bytes(data)
                else:
                    await connection.send_text(data)
                delivered += 1
            except Exception:  # noqa: BLE001 - dead peer; prune it
                self.disconnect(connection)
        return delivered

    async def broadcast_all(self, data: str | bytes | dict[str, Any]) -> int:
        delivered = 0
        for connection in list(self._connections):
            try:
                if isinstance(data, dict):
                    await connection.send_json(data)
                elif isinstance(data, bytes):
                    await connection.send_bytes(data)
                else:
                    await connection.send_text(data)
                delivered += 1
            except Exception:  # noqa: BLE001
                self.disconnect(connection)
        return delivered
