# Integration with spanstack-core Application + spanstack-http transports.
# Skipped when those packages are not installed (realtime itself is
# stdlib-only and integrates duck-typed).
import asyncio
import json

import pytest

pytest.importorskip("spanstack_core")
pytest.importorskip("spanstack_http")

from spanstack_core import Application  # noqa: E402
from spanstack_http import SSEResponse  # noqa: E402
from spanstack_realtime import InMemoryBroker, mount, sse_events  # noqa: E402


def test_mount_on_application_websocket_route():
    async def scenario():
        broker = InMemoryBroker(authorize=lambda channel, user: True)
        app = Application("realtime-test", env="testing")
        mount(app, broker, path="/ws/realtime", user_resolver=lambda ws: {"id": 1, "name": "Ada"})
        incoming = asyncio.Queue()
        for message in [
            {"type": "websocket.connect"},
            {
                "type": "websocket.receive",
                "text": json.dumps({"type": "subscribe", "channel": "presence-lobby"}),
            },
        ]:
            incoming.put_nowait(message)
        sent = []

        async def receive():
            return await incoming.get()

        async def send(message):
            sent.append(message)
            if message["type"] == "websocket.send":
                frame = json.loads(message["text"])
                if frame["type"] == "subscribed":
                    broker.broadcast("chat", "hello", channel="presence-lobby")
                if frame.get("event") == "chat":
                    incoming.put_nowait({"type": "websocket.disconnect", "code": 1000})

        scope = {
            "type": "websocket",
            "path": "/ws/realtime",
            "query_string": b"",
            "headers": [(b"host", b"testserver")],
            "client": ("testclient", 50000),
            "server": ("testserver", 80),
        }
        await asyncio.wait_for(app(scope, receive, send), timeout=2)
        frames = [json.loads(m["text"]) for m in sent if m["type"] == "websocket.send"]
        assert frames[0]["type"] == "subscribed"
        assert any(f.get("event") == "chat" and f["data"] == "hello" for f in frames)
        assert broker.channels() == []

    asyncio.run(scenario())


def test_sse_events_inside_sse_response():
    async def scenario():
        broker = InMemoryBroker()
        response = SSEResponse(sse_events(broker, ["news"], heartbeat=0.05))
        sent = []

        async def receive():  # pragma: no cover - never awaited by response
            return {"type": "http.disconnect"}

        async def send(message):
            sent.append(message)
            body = message.get("body", b"")
            if b"subscribed" in body:
                broker.broadcast("headline", {"t": 1}, channel="news")

        scope = {"type": "http", "path": "/realtime/events", "headers": []}
        task = asyncio.ensure_future(response(scope, receive, send))
        for _ in range(200):
            if any(b"headline" in m.get("body", b"") for m in sent):
                break
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert sent[0]["status"] == 200
        body = b"".join(m.get("body", b"") for m in sent)
        assert b"subscribed" in body and b"headline" in body

    asyncio.run(scenario())
