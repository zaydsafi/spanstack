# Spanstack advanced example 2 (0.16.0-alpha): realtime channels +
# notifications inbox + UI kit showcase.
# Run: spanstack dev --app examples/advanced2/main.py:app
#   GET  /ui                 UI kit showcase page
#   POST /notify {"user_id":"7","message":"hi"}  -> inbox + broadcast
#   GET  /inbox/7            list notifications for user 7
#   WS   /ws/realtime        subscribe {"type":"subscribe","channel":"news"}
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from spanstack_core import Application
from spanstack_http import HTMLResponse, Request
from spanstack_notifications import Notification, Notifier, make_realtime_hook
from spanstack_realtime import InMemoryBroker, mount
from spanstack_ui import showcase_page

app = Application("advanced2-example")
broker = InMemoryBroker()
mount(app, broker, path="/ws/realtime")
notifier = Notifier(broadcast=make_realtime_hook(broker))


class WelcomeNotification(Notification):
    def via(self, user: Any) -> list[str]:
        return ["database", "broadcast"]

    def to_broadcast(self, user: Any) -> dict[str, Any]:
        return {"channel": "news", "event": "notification.created", "data": dict(self.data)}


@app.get("/ui")
async def ui(request: Request) -> HTMLResponse:
    return HTMLResponse(showcase_page())


@app.post("/notify")
async def notify(request: Request) -> dict[str, Any]:
    body = await request.json()
    user = SimpleNamespace(id=str(body.get("user_id", "7")))
    result = notifier.send(user, WelcomeNotification(message=str(body.get("message", "hello"))))
    return {"delivered": result.sent_channels}


@app.get("/inbox/{user_id}")
async def inbox(request: Request, user_id: str) -> dict[str, Any]:
    records = notifier.list_notifications(user_id)
    return {
        "unread": notifier.unread_count(user_id),
        "items": [{"id": r.id, "type": r.type, "data": r.data} for r in records],
    }
