# Transport helpers: WebSocket handler, SSE stream, standalone ASGI app.
#
# Integration with the rest of Spanstack is duck-typed (this package has
# no dependencies):
#
#   from spanstack_core import Application
#   from spanstack_http import SSEResponse
#   from spanstack_realtime import InMemoryBroker, mount, sse_events
#
#   app = Application("shop")
#   broker = InMemoryBroker(authorize=authorize)
#   mount(app, broker, path="/ws/realtime")          # app.websocket(...)
#
#   @app.get("/realtime/events")
#   async def events(request):
#       channels = request.query_params.getlist("channel")
#       return SSEResponse(sse_events(broker, channels, user=request.user))
#
# Or skip the framework: ``RealtimeASGIApp(broker)`` is a complete ASGI
# app serving the WebSocket endpoint and the SSE endpoint itself.
#
# Wire protocol (JSON frames, identical on both transports):
#   client -> {"type": "subscribe", "channel": "presence-room1"}
#             {"type": "unsubscribe", "channel": "news"}
#             {"type": "publish", "channel": "news", "event": "chat",
#              "data": {...}}          (only if allow_client_events)
#             {"type": "ping"}
#   server -> {"type": "subscribed", "channel": ..., "members": [...]?}
#             {"type": "unsubscribed", "channel": ...}
#             {"type": "event", "channel": ..., "event": ..., "data": ...}
#             {"type": "error", "channel": ...?, "error": "..."}
#             {"type": "pong"}
from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
from collections.abc import AsyncGenerator, Awaitable, Callable
from typing import Any
from urllib.parse import parse_qsl

from spanstack_realtime.core import (
    RESERVED_EVENT_PREFIXES,
    AuthorizationError,
    InMemoryBroker,
    RealtimeError,
    Subscription,
)

__all__ = [
    "RealtimeASGIApp",
    "RealtimeSession",
    "format_sse_frame",
    "make_websocket_handler",
    "mount",
    "sse_events",
]

SendJson = Callable[[dict[str, Any]], Awaitable[None]]
UserResolver = Callable[[Any], Any]
"""``user_resolver(ws_or_scope)`` -> user | None (sync or async)."""


async def _resolve_user(resolver: UserResolver | None, subject: Any) -> Any:
    if resolver is None:
        return getattr(subject, "user", None)
    result = resolver(subject)
    if inspect.isawaitable(result):
        result = await result
    return result


class RealtimeSession:
    """One client's protocol state, independent of the transport.

    ``send_json`` is an async callable taking one frame dict. Feed
    decoded client frames to :meth:`handle_message`; subscription
    events are forwarded by per-subscription pump tasks.
    """

    def __init__(
        self,
        broker: InMemoryBroker,
        send_json: SendJson,
        *,
        user: Any = None,
        allow_client_events: bool = False,
    ) -> None:
        self.broker = broker
        self.user = user
        self.allow_client_events = allow_client_events
        self._send_json = send_json
        self._subscriptions: dict[str, Subscription] = {}
        self._pumps: dict[str, asyncio.Task[None]] = {}
        self.closed = False

    @property
    def channels(self) -> list[str]:
        return sorted(self._subscriptions)

    async def _send(self, frame: dict[str, Any]) -> None:
        if not self.closed:
            await self._send_json(frame)

    async def send_error(self, error: str, channel: str | None = None) -> None:
        frame: dict[str, Any] = {"type": "error", "error": error}
        if channel is not None:
            frame["channel"] = channel
        await self._send(frame)

    async def handle_message(self, frame: Any) -> None:
        if not isinstance(frame, dict):
            await self.send_error("frame must be a JSON object")
            return
        kind = frame.get("type")
        if kind == "ping":
            await self._send({"type": "pong"})
        elif kind == "subscribe":
            await self._subscribe(str(frame.get("channel") or ""))
        elif kind == "unsubscribe":
            await self._unsubscribe(str(frame.get("channel") or ""))
        elif kind == "publish":
            await self._publish(frame)
        else:
            await self.send_error(f"unknown frame type: {kind!r}")

    async def _subscribe(self, channel: str) -> None:
        if channel in self._subscriptions:
            await self._send({"type": "subscribed", "channel": channel})
            return
        try:
            subscription = await self.broker.subscribe(channel, user=self.user)
        except (AuthorizationError, RealtimeError) as exc:
            await self.send_error(str(exc), channel=channel or None)
            return
        self._subscriptions[channel] = subscription
        frame: dict[str, Any] = {"type": "subscribed", "channel": channel}
        if subscription.kind.value == "presence":
            frame["members"] = self.broker.presence_members(channel)
        await self._send(frame)
        self._pumps[channel] = asyncio.ensure_future(self._pump(subscription))

    async def _pump(self, subscription: Subscription) -> None:
        try:
            async for message in subscription:
                await self._send(message.to_frame())
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - dead transport; session ends
            await self.close()

    async def _unsubscribe(self, channel: str) -> None:
        subscription = self._subscriptions.pop(channel, None)
        pump = self._pumps.pop(channel, None)
        if pump is not None:
            pump.cancel()
        if subscription is not None:
            subscription.unsubscribe()
        await self._send({"type": "unsubscribed", "channel": channel})

    async def _publish(self, frame: dict[str, Any]) -> None:
        channel = str(frame.get("channel") or "")
        event = str(frame.get("event") or "")
        if not self.allow_client_events:
            await self.send_error("client publishing is disabled", channel=channel or None)
            return
        if channel not in self._subscriptions:
            await self.send_error("publish requires a subscription", channel=channel or None)
            return
        if not event or event.startswith(RESERVED_EVENT_PREFIXES):
            await self.send_error(f"event name not allowed: {event!r}", channel=channel)
            return
        self.broker.broadcast(event, frame.get("data"), channel=channel)

    async def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        for pump in self._pumps.values():
            pump.cancel()
        self._pumps.clear()
        for subscription in self._subscriptions.values():
            subscription.unsubscribe()
        self._subscriptions.clear()


def make_websocket_handler(
    broker: InMemoryBroker,
    *,
    user_resolver: UserResolver | None = None,
    allow_client_events: bool = False,
) -> Callable[[Any], Awaitable[None]]:
    """Handler for ``@app.websocket(path)`` (spanstack-http duck type).

    The connection object needs ``accept()``, ``send_json()``,
    ``receive_json()`` and ``close()`` — exactly spanstack_http's
    ``WebSocketConnection``. ``user_resolver(ws)`` supplies the user
    for private/presence authorization (default: ``ws.user``).
    """

    async def handler(ws: Any) -> None:
        user = await _resolve_user(user_resolver, ws)
        await ws.accept()
        session = RealtimeSession(
            broker, ws.send_json, user=user, allow_client_events=allow_client_events
        )
        try:
            while True:
                try:
                    frame = await ws.receive_json()
                except ValueError:
                    await session.send_error("frame is not valid JSON")
                    continue
                await session.handle_message(frame)
        except Exception:  # noqa: BLE001 - disconnect (WebSocketDisconnect) or dead peer
            pass
        finally:
            await session.close()

    return handler


def mount(
    app: Any,
    broker: InMemoryBroker,
    *,
    path: str = "/ws/realtime",
    user_resolver: UserResolver | None = None,
    allow_client_events: bool = False,
) -> Callable[[Any], Awaitable[None]]:
    """Register the WebSocket endpoint on a Spanstack ``Application``.

    Uses ``app.websocket(path)``; returns the handler. For SSE, return
    ``SSEResponse(sse_events(...))`` from a normal GET route (see the
    module docstring) or serve :class:`RealtimeASGIApp`.
    """
    handler = make_websocket_handler(
        broker, user_resolver=user_resolver, allow_client_events=allow_client_events
    )
    app.websocket(path)(handler)
    return handler


def format_sse_frame(frame: dict[str, Any]) -> str:
    """One SSE block carrying a protocol frame as JSON ``data:``.

    No ``event:`` line on purpose: EventSource ``onmessage`` then sees
    every frame, and the frame itself carries channel/event names.
    Compatible with spanstack_http's SSEResponse pre-formatted strings.
    """
    return f"data: {json.dumps(frame, ensure_ascii=False, default=str)}\n\n"


async def sse_events(
    broker: InMemoryBroker,
    channels: list[str] | tuple[str, ...],
    *,
    user: Any = None,
    heartbeat: float | None = 15.0,
) -> AsyncGenerator[str, None]:
    """Async iterator of SSE blocks for ``channels`` (one subscription each).

    Yields a ``subscribed`` frame per channel (with the presence roster
    where relevant), then ``event`` frames, plus ``: heartbeat``
    comments while idle. Authorization failures yield an ``error``
    frame for that channel and the rest still stream. Unsubscribes
    everything when the iterator is closed/cancelled.
    """
    subscriptions: list[Subscription] = []
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

    async def pump(subscription: Subscription) -> None:
        async for message in subscription:
            queue.put_nowait(message.to_frame())

    pumps: list[asyncio.Task[None]] = []
    try:
        for channel in channels:
            try:
                subscription = await broker.subscribe(channel, user=user)
            except (AuthorizationError, RealtimeError) as exc:
                yield format_sse_frame({"type": "error", "channel": channel, "error": str(exc)})
                continue
            subscriptions.append(subscription)
            frame: dict[str, Any] = {"type": "subscribed", "channel": channel}
            if subscription.kind.value == "presence":
                frame["members"] = broker.presence_members(channel)
            yield format_sse_frame(frame)
            pumps.append(asyncio.ensure_future(pump(subscription)))
        while subscriptions:
            try:
                if heartbeat:
                    item = await asyncio.wait_for(queue.get(), heartbeat)
                else:
                    item = await queue.get()
            except TimeoutError:
                yield ": heartbeat\n\n"
                continue
            if item is not None:
                yield format_sse_frame(item)
    finally:
        for pump_task in pumps:
            pump_task.cancel()
        for subscription in subscriptions:
            subscription.unsubscribe()


class _ASGIWebSocket:
    """Minimal WebSocketConnection-shaped adapter over raw ASGI."""

    def __init__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        self.scope = scope
        self._receive = receive
        self._send = send
        self.user: Any = None
        self.closed = False
        self._connect_consumed = False
        raw = scope.get("query_string", b"")
        query = raw.decode("latin-1") if isinstance(raw, bytes) else str(raw)
        self.query_params = dict(parse_qsl(query, keep_blank_values=True))

    async def accept(self) -> None:
        if not self._connect_consumed:
            self._connect_consumed = True
            message = await self._receive()
            if message["type"] == "websocket.disconnect":
                self.closed = True
                raise ConnectionError("client disconnected during handshake")
        await self._send({"type": "websocket.accept"})

    async def send_json(self, data: Any) -> None:
        await self._send(
            {"type": "websocket.send", "text": json.dumps(data, ensure_ascii=False, default=str)}
        )

    async def receive_json(self) -> Any:
        message = await self._receive()
        if message["type"] == "websocket.disconnect":
            self.closed = True
            raise ConnectionError("client disconnected")
        text = message.get("text")
        if text is None:
            text = (message.get("bytes") or b"").decode("utf-8", errors="replace")
        return json.loads(text)

    async def close(self, code: int = 1000) -> None:
        if not self.closed:
            self.closed = True
            await self._send({"type": "websocket.close", "code": code})


class RealtimeASGIApp:
    """Standalone ASGI app: WebSocket + SSE endpoints, no framework.

        app = RealtimeASGIApp(broker)   # /ws/realtime + /realtime/events
        # uvicorn module:app

    SSE channels come from repeated ``?channel=`` params (or one
    comma-separated ``?channels=a,b``). ``user_resolver`` receives the
    WebSocket adapter for WS scopes and the raw scope dict for HTTP.
    """

    def __init__(
        self,
        broker: InMemoryBroker,
        *,
        ws_path: str = "/ws/realtime",
        sse_path: str = "/realtime/events",
        user_resolver: UserResolver | None = None,
        allow_client_events: bool = False,
        heartbeat: float | None = 15.0,
    ) -> None:
        self.broker = broker
        self.ws_path = ws_path
        self.sse_path = sse_path
        self.user_resolver = user_resolver
        self.heartbeat = heartbeat
        self._ws_handler = make_websocket_handler(
            broker, user_resolver=user_resolver, allow_client_events=allow_client_events
        )

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        scope_type = scope.get("type")
        if scope_type == "lifespan":
            while True:
                message = await receive()
                if message["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif message["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        if scope_type == "websocket":
            if scope.get("path") != self.ws_path:
                await send({"type": "websocket.close", "code": 1008})
                return
            await self._ws_handler(_ASGIWebSocket(scope, receive, send))
            return
        if scope_type == "http" and scope.get("path") == self.sse_path:
            await self._serve_sse(scope, receive, send)
            return
        body = json.dumps({"error": "not found"}).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 404,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": body})

    async def _serve_sse(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        raw = scope.get("query_string", b"")
        query = raw.decode("latin-1") if isinstance(raw, bytes) else str(raw)
        params = parse_qsl(query, keep_blank_values=True)
        channels = [value for key, value in params if key == "channel" and value]
        for key, value in params:
            if key == "channels":
                channels.extend(part for part in value.split(",") if part)
        user = await _resolve_user(self.user_resolver, scope)
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    (b"content-type", b"text/event-stream; charset=utf-8"),
                    (b"cache-control", b"no-cache"),
                    (b"x-accel-buffering", b"no"),
                ],
            }
        )
        stream = sse_events(self.broker, channels, user=user, heartbeat=self.heartbeat)
        disconnect = asyncio.ensure_future(self._wait_disconnect(receive))
        try:
            async for block in stream:
                if disconnect.done():
                    break
                await send(
                    {
                        "type": "http.response.body",
                        "body": block.encode(),
                        "more_body": True,
                    }
                )
        finally:
            disconnect.cancel()
            await stream.aclose()
            with contextlib.suppress(Exception):  # peer may already be gone
                await send({"type": "http.response.body", "body": b""})

    @staticmethod
    async def _wait_disconnect(receive: Any) -> None:
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
