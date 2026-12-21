# spanstack-api

ASGI middleware bundle for Spanstack APIs. Duck-typed, stdlib-only —
wraps any ASGI app.

```python
from spanstack_api import (
    ApiVersionMiddleware,
    HealthRegistry,
    IdempotencyMiddleware,
    RequestIdMiddleware,
    mount_health,
)

registry = HealthRegistry()
registry.register("database", lambda: db.ping())  # readiness
registry.register("process", lambda: True, kind="live")  # liveness

app = mount_health(app, registry)
app = IdempotencyMiddleware(app)  # in-memory TTL store
app = ApiVersionMiddleware(app, ("v1", "v2"), default_version="v1")
app = RequestIdMiddleware(app)  # outermost: logs everything
```

- **`ApiVersionMiddleware`** — version from the `/v1/` URL prefix
  (stripped before the app sees it, original kept in
  `scope["api_version_original_path"]`) and/or the `Accept` header
  (`application/vnd.spanstack.v2+json` or `;version=2`). Sets
  `scope["api_version"]` + `scope["state"]["api_version"]`, echoes
  `X-API-Version`. Unsupported version or URL/Accept conflict → **406**.
  No version anywhere → `default_version`, else unversioned pass-through.
- **`IdempotencyMiddleware`** — `Idempotency-Key` on POST/PUT/PATCH:
  first response (status < 500) is stored under method+path+key with a
  body fingerprint; same key + same body replays it with
  `Idempotency-Replayed: true`; same key + different body → **409**.
  TTL store is pluggable via the `IdempotencyStore` protocol
  (`InMemoryIdempotencyStore` is process-local — use a shared store
  behind multiple workers). No in-flight locking: concurrent duplicates
  can both execute.
- **`RequestIdMiddleware`** — propagates a well-formed `X-Request-ID`
  or generates a UUID4; exposes it via `scope["request_id"]`,
  `scope["state"]["request_id"]` and the `current_request_id()`
  contextvar; sets the response header; emits one structured JSON
  access-log line per request (`spanstack.api.access` logger).
- **`mount_health(app, registry)`** — `GET/HEAD /health/live` (only
  `kind="live"` checks can fail it) and `/health/ready` (readiness
  checks; sync or async, bool / `(bool, detail)` / dict results,
  exceptions count as failures). 200 when ok, **503** with per-check
  detail otherwise.

ETag / `If-None-Match` handling already exists in `spanstack_http`
(`etag_for`) and `spanstack_cache` (`HttpCacheMiddleware`) and is
deliberately not duplicated here.
