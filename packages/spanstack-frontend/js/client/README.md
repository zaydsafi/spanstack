# @spanstack/client

> **Unpublished.** The `@spanstack` npm scope has **not** been verified or
> claimed, and these packages are not on npm. Use them via `file:`
> references to this repository (see `../README.md`) until publishing is
> sorted out. Version `0.16.0-alpha`.

```js
import { createClient, localStorageTokenStore } from '@spanstack/client';

const client = createClient({
  baseUrl: 'http://localhost:8000',
  tokenStore: localStorageTokenStore(),   // or memoryTokenStore() (default)
});
const notes = await client.get('/api/notes');            // envelope unwrapped -> data
const raw = await client.get('/api/notes', { raw: true }); // { status, headers, body }
await client.post('/api/notes', { title: 'Hi' });
await client.get('/api/notes', { query: { page: 2, tag: ['a', 'b'] } });
```

- **Envelope**: returns `data` from `{success:true,data}`; errors throw
  typed errors — `ValidationError` (422, `.fields`), `AuthError` (401),
  `SpanstackError` (other HTTP), `NetworkError`, `TimeoutError`.
- **Auth**: Bearer token injected from the token store; on 401 a single
  shared refresh runs (concurrent 401s queue on it), then each request is
  retried once. Refresh failure clears tokens and calls `onAuthFailure`.
  Pass `{ auth: false }` for login/register calls.
- **Retry**: idempotent methods only, on 5xx/network errors, exponential
  backoff + jitter, `Retry-After` honored. `retry: false | number | {retries, baseDelay, maxDelay}`.
- **Timeout**: `timeout` ms (default 30000, 0 disables), merged with a
  caller `signal`.
- **Upload**: `client.upload(path, file, { fields, onProgress })`.
  Progress requires `XMLHttpRequest`; with fetch there is no upload
  progress (documented limitation — `onProgress` simply is not called).
- **WebSocket**: `client.websocket('/ws', { onMessage, reconnect: true })`
  with `send`/`sendJson`/`close`, queued sends, reconnect backoff.
  **SSE**: `client.events('/api/events', { onMessage, events: { tick: fn } })`
  (EventSource cannot send Authorization headers).
- **Token stores**: `memoryTokenStore()`, `localStorageTokenStore()`
  (SSR-safe fallback to memory; XSS-readable), `cookieTokenStore()`
  (JS-written cookies are never httpOnly — see source notes), or any
  object with `getAccessToken/getRefreshToken/setTokens/clear`.
- **Form + query cores**: `createForm`, `mapValidationErrors`,
  `createQueryCache`, `createMutation` — framework-free, used by the
  React/Vue bindings.
