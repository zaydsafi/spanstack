# Spanstack API: ASGI middleware bundle (duck-typed, stdlib-only).
# ETag handling already lives in spanstack_http / spanstack_cache and is
# intentionally not duplicated here.
from spanstack_api.health import HealthMiddleware, HealthRegistry, mount_health
from spanstack_api.middleware import (
    ApiVersionMiddleware,
    IdempotencyMiddleware,
    IdempotencyRecord,
    IdempotencyStore,
    InMemoryIdempotencyStore,
    RequestIdMiddleware,
    current_request_id,
)

__version__ = "0.20.0-alpha"

__all__ = [
    "ApiVersionMiddleware",
    "HealthMiddleware",
    "HealthRegistry",
    "IdempotencyMiddleware",
    "IdempotencyRecord",
    "IdempotencyStore",
    "InMemoryIdempotencyStore",
    "RequestIdMiddleware",
    "__version__",
    "current_request_id",
    "mount_health",
]
