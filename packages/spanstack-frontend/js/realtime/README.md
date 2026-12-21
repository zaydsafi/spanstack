# @spanstack/realtime

Channel pub/sub client for the Python `spanstack-realtime` package.
Zero dependencies; WebSocket by default, SSE (`transport: 'sse'`) as a
receive-only alternative. Reconnects with exponential backoff and
resubscribes automatically.

```js
import { createRealtimeClient } from '@spanstack/realtime';

const realtime = createRealtimeClient({
  url: 'ws://localhost:8000/ws/realtime',
  token: authToken, // appended as ?token= for server user resolution
});

const room = realtime.subscribe('presence-room1', {
  onMembers: (members) => renderRoster(members),
  onMemberAdded: (member) => addToRoster(member),
  onMemberRemoved: (member) => removeFromRoster(member),
});
room.bind('chat.message', (data) => appendMessage(data));
room.publish('chat.message', { text: 'hi' }); // needs server allow_client_events

realtime.subscribe('private-user.7').bind('notification.created', showToast);
realtime.disconnect();
```

- Channels: `news` (public), `private-…` (server-authorized),
  `presence-…` (authorized + roster via `channel.members` and the
  presence callbacks). `bind('*', cb)` receives every event.
- Options: `transport`, `token`, `reconnect`, `baseDelay`, `maxDelay`,
  `maxRetries`, `heartbeatMs` (WebSocket ping, 0 disables),
  `onOpen/onClose/onError/onStateChange`, plus injectable
  `WebSocketImpl`/`EventSourceImpl`/timers for tests and Node.
- SSE notes: the channel set is fixed per connection, so subscribing
  or unsubscribing reconnects the `EventSource`; `publish()` throws.
