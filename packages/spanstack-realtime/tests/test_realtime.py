# spanstack-realtime: broker, presence, session protocol, ASGI helpers.
import asyncio
import json

import pytest
from spanstack_realtime import (
    AuthorizationError,
    ChannelKind,
    InMemoryBroker,
    RealtimeASGIApp,
    RealtimeError,
    RealtimeSession,
    format_sse_frame,
    make_websocket_handler,
    mount,
    parse_channel,
    sse_events,
)


def run(coro):
    return asyncio.run(coro)


class User:
    def __init__(self, id, name=None):
        self.id = id
        self.name = name


# -- channel parsing ----------------------------------------------------
def test_parse_channel_prefixes_and_explicit_kind():
    assert parse_channel("news") == (ChannelKind.PUBLIC, "news")
    assert parse_channel("private-orders") == (ChannelKind.PRIVATE, "orders")
    assert parse_channel("presence-room1") == (ChannelKind.PRESENCE, "room1")
    assert parse_channel("orders", kind="private") == (ChannelKind.PRIVATE, "orders")


def test_parse_channel_rejects_bad_names():
    for bad in ["", "  ", "has space", "private-", "x" * 201]:
        with pytest.raises(RealtimeError):
            parse_channel(bad)


# -- public pub/sub -------------------------------------------------------
def test_public_broadcast_reaches_subscribers_only():
    async def scenario():
        broker = InMemoryBroker()
        a = await broker.subscribe("news")
        b = await broker.subscribe("news")
        other = await broker.subscribe("sports")
        assert broker.broadcast("headline", {"t": "hi"}, channel="news") == 2
        assert broker.publish("news", "headline", {"t": "again"}) == 2
        first = await a.get(timeout=1)
        assert (first.channel, first.event, first.data) == ("news", "headline", {"t": "hi"})
        assert (await b.get(timeout=1)).data == {"t": "hi"}
        assert other.dropped == 0
        with pytest.raises(TimeoutError):
            await other.get(timeout=0.05)
        assert broker.channels() == ["news", "sports"]
        assert broker.subscriber_count("news") == 2

    run(scenario())


def test_broadcast_requires_channel_and_event():
    broker = InMemoryBroker()
    with pytest.raises(RealtimeError):
        broker.broadcast("evt", {})
    with pytest.raises(RealtimeError):
        broker.broadcast("", {}, channel="news")


def test_unsubscribe_stops_delivery_and_ends_iteration():
    async def scenario():
        broker = InMemoryBroker()
        sub = await broker.subscribe("news")
        broker.broadcast("a", 1, channel="news")
        sub.unsubscribe()
        assert broker.broadcast("b", 2, channel="news") == 0
        assert broker.channels() == []
        seen = [message.event async for message in sub]
        assert seen == ["a"]  # queued message drains, then iteration ends

    run(scenario())


def test_slow_consumer_drops_instead_of_blocking():
    async def scenario():
        broker = InMemoryBroker(queue_size=2)
        sub = await broker.subscribe("news")
        delivered = [broker.broadcast("n", i, channel="news") for i in range(5)]
        assert delivered == [1, 1, 0, 0, 0]
        assert sub.dropped == 3

    run(scenario())


def test_exclude_and_abroadcast():
    async def scenario():
        broker = InMemoryBroker()
        a = await broker.subscribe("news")
        b = await broker.subscribe("news")
        assert broker.broadcast("e", 1, channel="news", exclude={a}) == 1
        assert await broker.abroadcast("e", 2, channel="news") == 2
        assert (await a.get(timeout=1)).data == 2
        assert (await b.get(timeout=1)).data == 1

    run(scenario())


# -- private / presence authorization --------------------------------------
def test_private_channel_requires_authorize_callback():
    async def scenario():
        broker = InMemoryBroker()
        with pytest.raises(AuthorizationError):
            await broker.subscribe("private-orders", user=User(1))

    run(scenario())


def test_private_channel_authorize_sync_and_async():
    async def scenario():
        def authorize(channel, user):
            return user is not None and channel == f"private-user.{user.id}"

        broker = InMemoryBroker(authorize=authorize)
        sub = await broker.subscribe("private-user.7", user=User(7))
        assert sub.kind is ChannelKind.PRIVATE
        with pytest.raises(AuthorizationError):
            await broker.subscribe("private-user.7", user=User(8))
        with pytest.raises(AuthorizationError):
            await broker.subscribe("private-user.7", user=None)

        async def async_authorize(channel, user):
            return True

        broker2 = InMemoryBroker(authorize=async_authorize)
        await broker2.subscribe("private-anything", user=None)

    run(scenario())


def test_public_channel_never_calls_authorize():
    async def scenario():
        def authorize(channel, user):  # pragma: no cover - must not run
            raise AssertionError("authorize called for public channel")

        broker = InMemoryBroker(authorize=authorize)
        await broker.subscribe("news", user=None)

    run(scenario())


def test_presence_roster_join_leave_events():
    async def scenario():
        broker = InMemoryBroker(authorize=lambda channel, user: user is not None)
        ada = await broker.subscribe("presence-room", user=User(1, "Ada"))
        welcome = await ada.get(timeout=1)
        assert welcome.event == "presence:subscription_succeeded"
        assert welcome.data["members"] == [{"id": 1, "name": "Ada"}]

        grace = await broker.subscribe("presence-room", user=User(2, "Grace"))
        assert (await grace.get(timeout=1)).data["members"] == [
            {"id": 1, "name": "Ada"},
            {"id": 2, "name": "Grace"},
        ]
        added = await ada.get(timeout=1)
        assert added.event == "presence:member_added"
        assert added.data["member"] == {"id": 2, "name": "Grace"}
        assert broker.presence_members("presence-room") == [
            {"id": 1, "name": "Ada"},
            {"id": 2, "name": "Grace"},
        ]

        grace.unsubscribe()
        removed = await ada.get(timeout=1)
        assert removed.event == "presence:member_removed"
        assert removed.data["member"]["id"] == 2
        assert broker.presence_members("presence-room") == [{"id": 1, "name": "Ada"}]

    run(scenario())


def test_presence_member_info_from_authorize_dict():
    async def scenario():
        broker = InMemoryBroker(
            authorize=lambda channel, user: {"id": "u-9", "name": "Custom", "role": "mod"}
        )
        sub = await broker.subscribe("presence-room", user=User(9))
        assert sub.member_id == "u-9"
        assert broker.presence_members("presence-room")[0]["role"] == "mod"

    run(scenario())


def test_presence_same_member_two_connections_counts_once():
    async def scenario():
        broker = InMemoryBroker(authorize=lambda channel, user: True)
        first = await broker.subscribe("presence-room", user=User(1, "Ada"))
        watcher = await broker.subscribe("presence-room", user=User(2, "Grace"))
        await watcher.get(timeout=1)  # subscription_succeeded
        second = await broker.subscribe("presence-room", user=User(1, "Ada"))
        await second.get(timeout=1)
        # No member_added for Ada's second connection.
        with pytest.raises(TimeoutError):
            await watcher.get(timeout=0.05)
        first.unsubscribe()  # still connected via `second`
        with pytest.raises(TimeoutError):
            await watcher.get(timeout=0.05)
        second.unsubscribe()
        removed = await watcher.get(timeout=1)
        assert removed.event == "presence:member_removed"

    run(scenario())


def test_presence_requires_member_id():
    async def scenario():
        broker = InMemoryBroker(authorize=lambda channel, user: True)
        with pytest.raises(AuthorizationError):
            await broker.subscribe("presence-room", user={"name": "NoId"})

    run(scenario())


def test_broker_close_drops_everything():
    async def scenario():
        broker = InMemoryBroker(authorize=lambda c, u: True)
        sub = await broker.subscribe("presence-room", user=User(1))
        broker.close()
        assert broker.channels() == []
        assert broker.presence_members("presence-room") == []
        assert sub.closed

    run(scenario())


# -- session protocol --------------------------------------------------------
def make_session(broker, user=None, **kwargs):
    sent = []

    async def send_json(frame):
        sent.append(frame)

    return RealtimeSession(broker, send_json, user=user, **kwargs), sent


def test_session_subscribe_broadcast_unsubscribe_ping():
    async def scenario():
        broker = InMemoryBroker()
        session, sent = make_session(broker)
        await session.handle_message({"type": "ping"})
        await session.handle_message({"type": "subscribe", "channel": "news"})
        broker.broadcast("headline", {"t": 1}, channel="news")
        await asyncio.sleep(0.05)
        await session.handle_message({"type": "unsubscribe", "channel": "news"})
        broker.broadcast("headline", {"t": 2}, channel="news")
        await asyncio.sleep(0.05)
        assert sent[0] == {"type": "pong"}
        assert sent[1] == {"type": "subscribed", "channel": "news"}
        assert sent[2]["type"] == "event" and sent[2]["data"] == {"t": 1}
        assert sent[3] == {"type": "unsubscribed", "channel": "news"}
        assert len(sent) == 4
        await session.close()

    run(scenario())


def test_session_private_denied_and_bad_frames():
    async def scenario():
        broker = InMemoryBroker(authorize=lambda channel, user: False)
        session, sent = make_session(broker, user=User(1))
        await session.handle_message({"type": "subscribe", "channel": "private-x"})
        await session.handle_message({"type": "bogus"})
        await session.handle_message("not-a-dict")
        assert [frame["type"] for frame in sent] == ["error", "error", "error"]
        assert sent[0]["channel"] == "private-x"
        assert session.channels == []
        await session.close()

    run(scenario())


def test_session_presence_subscribed_frame_has_roster():
    async def scenario():
        broker = InMemoryBroker(authorize=lambda channel, user: True)
        session, sent = make_session(broker, user=User(3, "Lin"))
        await session.handle_message({"type": "subscribe", "channel": "presence-room"})
        await asyncio.sleep(0.05)
        assert sent[0]["type"] == "subscribed"
        assert sent[0]["members"] == [{"id": 3, "name": "Lin"}]
        # The broker's subscription_succeeded also arrives as an event.
        assert sent[1]["event"] == "presence:subscription_succeeded"
        await session.close()
        assert broker.presence_members("presence-room") == []

    run(scenario())


def test_session_client_publish_gated():
    async def scenario():
        broker = InMemoryBroker()
        watcher = await broker.subscribe("news")
        session, sent = make_session(broker)  # client events off by default
        await session.handle_message({"type": "subscribe", "channel": "news"})
        await session.handle_message(
            {"type": "publish", "channel": "news", "event": "chat", "data": "hi"}
        )
        assert sent[-1]["type"] == "error"
        await session.close()

        session2, _sent2 = make_session(broker, allow_client_events=True)
        await session2.handle_message({"type": "subscribe", "channel": "news"})
        await session2.handle_message(
            {"type": "publish", "channel": "news", "event": "chat", "data": "hi"}
        )
        assert (await watcher.get(timeout=1)).data == "hi"
        # Reserved events cannot be forged; unsubscribed channels rejected.
        await session2.handle_message(
            {"type": "publish", "channel": "news", "event": "presence:member_added"}
        )
        await session2.handle_message(
            {"type": "publish", "channel": "other", "event": "chat", "data": 1}
        )
        errors = [f for f in _sent2 if f["type"] == "error"]
        assert len(errors) == 2
        await session2.close()

    run(scenario())


# -- websocket handler / mount ------------------------------------------------
class FakeWebSocket:
    """spanstack_http.WebSocketConnection-shaped test double."""

    def __init__(self, incoming, user=None):
        self.incoming = list(incoming)
        self.sent = []
        self.user = user
        self.closed = False
        self.accepted = False

    async def accept(self):
        self.accepted = True

    async def send_json(self, data):
        self.sent.append(data)

    async def receive_json(self):
        await asyncio.sleep(0.01)  # let pumps flush between frames
        if not self.incoming:
            self.closed = True
            raise ConnectionError("disconnect")
        frame = self.incoming.pop(0)
        if isinstance(frame, Exception):
            raise frame
        return frame

    async def close(self, code=1000):
        self.closed = True


def test_websocket_handler_roundtrip_and_cleanup():
    async def scenario():
        broker = InMemoryBroker(authorize=lambda channel, user: user is not None)
        handler = make_websocket_handler(broker)
        ws = FakeWebSocket(
            [
                {"type": "subscribe", "channel": "presence-room"},
                ValueError("bad json"),
                {"type": "ping"},
            ],
            user=User(1, "Ada"),
        )
        task = asyncio.ensure_future(handler(ws))
        for _ in range(100):  # broadcast once subscribed, before disconnect
            if any(frame["type"] == "subscribed" for frame in ws.sent):
                break
            await asyncio.sleep(0.005)
        broker.broadcast("chat", "hello", channel="presence-room")
        await asyncio.wait_for(task, timeout=2)
        types = [frame["type"] for frame in ws.sent]
        assert types[0] == "subscribed"
        assert "error" in types  # bad JSON reported, connection kept
        assert "pong" in types
        events = [f for f in ws.sent if f["type"] == "event"]
        assert any(f["event"] == "chat" and f["data"] == "hello" for f in events)
        # Disconnect cleaned up the presence roster.
        assert broker.presence_members("presence-room") == []
        assert broker.channels() == []

    run(scenario())


def test_mount_registers_on_app_websocket():
    registered = {}

    class FakeApp:
        def websocket(self, path):
            def decorator(handler):
                registered[path] = handler
                return handler

            return decorator

    broker = InMemoryBroker()
    handler = mount(FakeApp(), broker, path="/ws/rt")
    assert registered["/ws/rt"] is handler


# -- SSE ----------------------------------------------------------------------
def test_format_sse_frame():
    block = format_sse_frame({"type": "event", "channel": "news", "data": {"x": 1}})
    assert block.startswith("data: ")
    assert block.endswith("\n\n")
    assert json.loads(block[len("data: ") :])["data"] == {"x": 1}


def test_sse_events_stream_and_auth_error():
    async def scenario():
        broker = InMemoryBroker(authorize=lambda channel, user: False)
        stream = sse_events(broker, ["news", "private-x"], heartbeat=0.05)
        first = json.loads((await anext(stream))[len("data: ") :])
        second = json.loads((await anext(stream))[len("data: ") :])
        assert first == {"type": "subscribed", "channel": "news"}
        assert second["type"] == "error" and second["channel"] == "private-x"
        broker.broadcast("headline", {"t": 1}, channel="news")
        third = json.loads((await anext(stream))[len("data: ") :])
        assert third["event"] == "headline"
        heartbeat = await anext(stream)
        assert heartbeat == ": heartbeat\n\n"
        await stream.aclose()
        assert broker.channels() == []  # unsubscribed on close

    run(scenario())


# -- standalone ASGI app --------------------------------------------------------
def drive_asgi(app, scope, incoming):
    queue = asyncio.Queue()
    for message in incoming:
        queue.put_nowait(message)
    sent = []

    async def receive():
        return await queue.get()

    async def send(message):
        sent.append(message)

    run(app(scope, receive, send))
    return sent


def test_asgi_websocket_endpoint():
    broker = InMemoryBroker()
    app = RealtimeASGIApp(broker)
    sent = drive_asgi(
        app,
        {"type": "websocket", "path": "/ws/realtime", "query_string": b"", "headers": []},
        [
            {"type": "websocket.connect"},
            {
                "type": "websocket.receive",
                "text": json.dumps({"type": "subscribe", "channel": "news"}),
            },
            {"type": "websocket.receive", "text": json.dumps({"type": "ping"})},
            {"type": "websocket.disconnect", "code": 1000},
        ],
    )
    assert sent[0]["type"] == "websocket.accept"
    frames = [json.loads(m["text"]) for m in sent[1:] if m["type"] == "websocket.send"]
    assert frames[0] == {"type": "subscribed", "channel": "news"}
    assert frames[1] == {"type": "pong"}
    assert broker.channels() == []


def test_asgi_websocket_wrong_path_rejected():
    app = RealtimeASGIApp(InMemoryBroker())
    sent = drive_asgi(
        app,
        {"type": "websocket", "path": "/nope", "query_string": b"", "headers": []},
        [{"type": "websocket.connect"}],
    )
    assert sent == [{"type": "websocket.close", "code": 1008}]


def test_asgi_sse_endpoint_and_404():
    async def scenario():
        broker = InMemoryBroker()
        app = RealtimeASGIApp(broker, heartbeat=0.05)
        sent = []
        incoming = asyncio.Queue()

        async def receive():
            return await incoming.get()

        async def send(message):
            sent.append(message)
            if message["type"] == "http.response.body" and b"subscribed" in message["body"]:
                broker.broadcast("headline", {"t": 1}, channel="news")
            if message["type"] == "http.response.body" and b"headline" in message["body"]:
                incoming.put_nowait({"type": "http.disconnect"})

        scope = {
            "type": "http",
            "path": "/realtime/events",
            "query_string": b"channel=news",
            "headers": [],
        }
        await asyncio.wait_for(app(scope, receive, send), timeout=2)
        assert sent[0]["status"] == 200
        headers = dict(sent[0]["headers"])
        assert headers[b"content-type"].startswith(b"text/event-stream")
        body = b"".join(m.get("body", b"") for m in sent[1:])
        assert b"subscribed" in body and b"headline" in body
        assert broker.channels() == []

    run(scenario())
    app = RealtimeASGIApp(InMemoryBroker())
    sent = drive_asgi(
        app, {"type": "http", "path": "/missing", "query_string": b"", "headers": []}, []
    )
    assert sent[0]["status"] == 404


async def test_broadcast_from_other_thread_wakes_subscriber():
    import threading

    broker = InMemoryBroker()
    sub = await broker.subscribe("news")
    thread = threading.Thread(target=lambda: broker.broadcast("ping", {"n": 1}, channel="news"))
    thread.start()
    thread.join()
    message = await sub.get(timeout=2)
    assert message.event == "ping" and message.data == {"n": 1}
