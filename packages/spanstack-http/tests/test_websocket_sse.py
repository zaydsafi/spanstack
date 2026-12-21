import asyncio
import json

import pytest
from spanstack_http import Hub, SSEResponse, TestClient, format_sse
from spanstack_http.websocket import WebSocketConnection, WebSocketDisconnect


def run_ws(app, path, incoming):
    """Drive an ASGI app with a websocket scope; return sent messages."""
    queue = asyncio.Queue()
    for message in incoming:
        queue.put_nowait(message)
    sent = []
    scope = {
        "type": "websocket",
        "path": path,
        "query_string": b"room=general",
        "headers": [(b"host", b"testserver"), (b"cookie", b"session=abc")],
        "client": ("testclient", 50000),
        "server": ("testserver", 80),
    }

    async def receive():
        return await queue.get()

    async def send(message):
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    return sent


def test_websocket_echo_via_application():
    from spanstack_core import Application

    app = Application("ws-test", env="testing")

    @app.websocket("/ws/{room}")
    async def echo(ws):
        await ws.accept()
        assert ws.path_params["room"] == "general"
        assert ws.query_params["room"] == "general"
        assert ws.cookies["session"] == "abc"
        data = await ws.receive_json()
        await ws.send_json({"echo": data})
        await ws.send_text("done")
        await ws.close(1000)

    sent = run_ws(
        app,
        "/ws/general",
        [
            {"type": "websocket.connect"},
            {"type": "websocket.receive", "text": json.dumps({"hello": "world"})},
        ],
    )
    assert sent[0]["type"] == "websocket.accept"
    assert json.loads(sent[1]["text"]) == {"echo": {"hello": "world"}}
    assert sent[2] == {"type": "websocket.send", "text": "done"}
    assert sent[3]["type"] == "websocket.close"
    assert sent[3]["code"] == 1000


def test_websocket_unknown_route_and_auth_hook():
    from spanstack_core import Application

    app = Application("ws-test", env="testing")

    async def deny(ws):
        return False

    @app.websocket("/private", auth=deny)
    async def private(ws):  # pragma: no cover - never runs
        await ws.accept()

    sent = run_ws(app, "/missing", [{"type": "websocket.connect"}])
    assert sent == [
        {"type": "websocket.close", "code": 1008, "reason": "No WebSocket route for this path"}
    ]
    sent = run_ws(app, "/private", [{"type": "websocket.connect"}])
    assert sent[0]["code"] == 1008


def test_websocket_disconnect_raises():
    async def handler():
        queue = asyncio.Queue()
        queue.put_nowait({"type": "websocket.connect"})
        queue.put_nowait({"type": "websocket.disconnect", "code": 1001})
        sent = []

        async def receive():
            return await queue.get()

        async def send(message):
            sent.append(message)

        ws = WebSocketConnection({"type": "websocket", "path": "/ws", "headers": []}, receive, send)
        await ws.accept()
        with pytest.raises(WebSocketDisconnect) as excinfo:
            await ws.receive_text()
        assert excinfo.value.code == 1001

    asyncio.run(handler())


def test_hub_rooms_broadcast_and_prune():
    async def scenario():
        hub = Hub()
        received = {"a": [], "b": [], "dead": []}

        def make_connection(name, fail=False):
            async def receive():
                return {"type": "websocket.connect"}

            async def send(message):
                if fail:
                    raise ConnectionError("gone")
                received[name].append(message)

            return WebSocketConnection(
                {"type": "websocket", "path": "/ws", "headers": []}, receive, send
            )

        a, b, dead = make_connection("a"), make_connection("b"), make_connection("dead", fail=True)
        hub.join("room", a)
        hub.join("room", b)
        hub.join("room", dead)
        hub.join("other", a)
        assert len(hub) == 3
        delivered = await hub.broadcast("room", {"msg": "hi"}, exclude=[b])
        assert delivered == 1
        assert json.loads(received["a"][0]["text"]) == {"msg": "hi"}
        assert received["b"] == []
        assert dead not in hub.members("room")  # pruned after failure
        hub.leave("room", a)
        assert hub.rooms() == ["other", "room"]
        hub.disconnect(a)
        assert "other" not in hub.rooms()

    asyncio.run(scenario())


def test_format_sse():
    assert format_sse("hello") == "data: hello\n\n"
    assert format_sse({"a": 1}, event="update", id=3, retry=1000) == (
        'event: update\nid: 3\nretry: 1000\ndata: {"a": 1}\n\n'
    )
    assert format_sse("line1\nline2") == "data: line1\ndata: line2\n\n"


def test_sse_response_streams_events():
    from spanstack_core import Application

    app = Application("sse-test", env="testing")

    @app.get("/events")
    async def events():
        async def stream():
            yield {"data": {"n": 1}, "event": "tick", "id": 1}
            yield "plain"
            yield {"n": 2}

        return SSEResponse(stream())

    response = TestClient(app).get("/events")
    assert response.status_code == 200
    assert response.headers.get("content-type").startswith("text/event-stream")
    assert response.headers.get("cache-control") == "no-cache"
    assert 'event: tick\nid: 1\ndata: {"n": 1}\n\n' in response.text
    assert "data: plain\n\n" in response.text
    assert 'data: {"n": 2}\n\n' in response.text


def test_sse_heartbeat():
    async def scenario():
        async def slow():
            await asyncio.sleep(0.05)
            yield "late"

        response = SSEResponse(slow(), heartbeat=0.01)
        chunks = []
        scope = {"type": "http", "method": "GET", "headers": []}

        async def receive():
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))

        await response(scope, receive, send)
        return b"".join(chunks).decode()

    text = asyncio.run(scenario())
    assert ": heartbeat\n\n" in text
    assert "data: late\n\n" in text
