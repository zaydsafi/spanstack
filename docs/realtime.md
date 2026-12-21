# Realtime channels (`spanstack-realtime`, 0.16.0-alpha)

Public/private/presence channel pub/sub for Spanstack. Stdlib-only;
integrates duck-typed with `spanstack-core` `Application` and
`spanstack-http` (`WebSocketConnection`, `SSEResponse`), or runs
standalone as an ASGI app. JS client: `@spanstack/realtime`
(`packages/spanstack-frontend/js/realtime`).

```python
from spanstack_core import Application
from spanstack_http import SSEResponse
from spanstack_realtime import InMemoryBroker, mount, sse_events


async def authorize(channel, user):
    # private-/presence- channels only; return False/None to deny.
    # For presence, return member info dict (with "id") or True.
    return user is not None and channel in (f"private-user.{user.id}", "presence-lobby")


app = Application("shop")
broker = InMemoryBroker(authorize=authorize)
mount(app, broker, path="/ws/realtime")  # user from ws.user by default


@app.get("/realtime/events")
async def events(request):
    return SSEResponse(sse_events(broker, ["news"], user=request.user))


# Server-side publish from anywhere in the event-loop thread:
broker.broadcast("order.shipped", {"id": 42}, channel="private-user.7")
```

- Channels: `news` public, `private-…` authorized, `presence-…`
  authorized + roster. Presence emits `presence:subscription_succeeded`
  (full roster to the joiner), `presence:member_added`,
  `presence:member_removed`; `broker.presence_members(channel)` reads
  the roster. Same member on two connections counts once.
- Broker API: `await broker.subscribe(channel, user=...)` → async
  iterator of `Message`; `sub.unsubscribe()`;
  `broker.broadcast(event, data, channel=...)` (sync, returns delivery
  count; slow consumers drop into `sub.dropped`, never block);
  `broker.publish(channel, event, data)` alias.
- Transports share one JSON frame protocol (`subscribe`/`unsubscribe`/
  `publish`/`ping` in; `subscribed`/`event`/`error`/`pong` out).
  Client publishing is off unless `allow_client_events=True`, and
  reserved `presence:`/`spanstack:` events cannot be forged.
- `RealtimeASGIApp(broker)` serves `/ws/realtime` + `/realtime/events`
  (SSE, `?channel=a&channel=b`) with no framework. `user_resolver`
  maps a WebSocket/scope to the user for authorization.
- `sse_events(...)` yields pre-formatted SSE blocks, so it drops into
  `SSEResponse` directly; heartbeat comments keep proxies from idling
  the connection out.

Limits: single-process in-memory broker (no Redis/cross-process
fan-out — broadcasts reach only this process's subscribers); no
message persistence/replay; SSE is receive-only and its channel set is
fixed per connection; authorization is entirely the callback's job
(authenticate the user before `mount`/in `user_resolver`).
