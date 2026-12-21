# API toolkit (`spanstack-api`) — TESTED

ASGI middleware: API versioning (URL prefix + Accept header, 406 unsupported), idempotency keys (replay-safe POST/PUT/PATCH, 409 on body mismatch), request-id + structured JSON access log, health/readiness/liveness probes (`mount_health`). ETag/conditional requests already exist in spanstack-http/cache — not duplicated. Limits: in-memory idempotency store is process-local.
