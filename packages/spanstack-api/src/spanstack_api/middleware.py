# Spanstack API middleware bundle (ASGI, duck-typed: no dependencies).
#
# ETag / If-None-Match handling already exists in spanstack_http
# (etag_for, Response.set_etag) and spanstack_cache (HttpCacheMiddleware);
# it is deliberately NOT duplicated here.
from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable, MutableMapping
from dataclasses import dataclass
from typing import Any, Protocol

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

__all__ = [
    "ApiVersionMiddleware",
    "IdempotencyMiddleware",
    "IdempotencyRecord",
    "IdempotencyStore",
    "InMemoryIdempotencyStore",
    "RequestIdMiddleware",
    "current_request_id",
]


def _headers(scope: Scope) -> dict[str, str]:
    return {
        key.decode("latin-1").lower(): value.decode("latin-1")
        for key, value in scope.get("headers", [])
    }


def _set_response_header(
    headers: list[tuple[bytes, bytes]], name: str, value: str
) -> list[tuple[bytes, bytes]]:
    lowered = name.lower().encode("latin-1")
    kept = [(k, v) for k, v in headers if k.lower() != lowered]
    kept.append((lowered, value.encode("latin-1")))
    return kept


async def _send_json(send: Send, status: int, payload: dict[str, Any]) -> None:
    body = json.dumps(payload).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


def _state(scope: Scope) -> dict[str, Any]:
    state = scope.get("state")
    if not isinstance(state, dict):
        state = {}
        scope["state"] = state
    return state


# ---------------------------------------------------------------------------
# API versioning
# ---------------------------------------------------------------------------

_URL_VERSION_RE = re.compile(r"^/v(\d+)(/.*)?$")
_ACCEPT_VERSION_RE = re.compile(r"(?:^|[.;\s])version\s*=\s*\"?v?(\d+)\"?", re.IGNORECASE)
_ACCEPT_VENDOR_RE = re.compile(r"application/vnd\.[^+,;\s]*\.v(\d+)(?:\+[^,;\s]*)?", re.IGNORECASE)


def _normalize_version(version: str | int) -> str:
    text = str(version).strip().lower()
    if text.startswith("v"):
        text = text[1:]
    if not text.isdigit():
        raise ValueError(f"invalid API version {version!r}; use e.g. 'v1' or 1")
    return f"v{int(text)}"


class ApiVersionMiddleware:
    """Resolve the API version from the URL prefix and/or Accept header.

    - URL: ``/v1/users`` -> version ``v1``; the prefix is stripped from
      ``scope["path"]``/``raw_path`` before the app sees it (the original
      is kept in ``scope["api_version_original_path"]``).
    - Accept: ``application/vnd.spanstack.v2+json`` or a
      ``version=2`` / ``version=v2`` media-type parameter.
    - Both present but disagreeing, or a version outside
      ``supported_versions``, answers **406** without calling the app.
    - Neither present: ``default_version`` if given, else the request
      passes through unversioned (no header added).

    The resolved version is stored in ``scope["api_version"]`` and
    ``scope["state"]["api_version"]`` and echoed in the
    ``X-API-Version`` response header (configurable).
    """

    def __init__(
        self,
        app: ASGIApp,
        supported_versions: Any = ("v1",),
        *,
        default_version: str | int | None = None,
        response_header: str = "x-api-version",
    ) -> None:
        self.app = app
        self.supported = tuple(_normalize_version(v) for v in supported_versions)
        if not self.supported:
            raise ValueError("supported_versions must not be empty")
        self.default = _normalize_version(default_version) if default_version else None
        if self.default is not None and self.default not in self.supported:
            raise ValueError(f"default_version {self.default} is not in supported_versions")
        self.response_header = response_header

    def _accept_version(self, accept: str) -> str | None:
        vendor = _ACCEPT_VENDOR_RE.search(accept)
        if vendor:
            return f"v{int(vendor.group(1))}"
        param = _ACCEPT_VERSION_RE.search(accept)
        if param:
            return f"v{int(param.group(1))}"
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "/")
        url_version: str | None = None
        stripped_path = path
        match = _URL_VERSION_RE.match(path)
        if match:
            url_version = f"v{int(match.group(1))}"
            stripped_path = match.group(2) or "/"
        accept_version = self._accept_version(_headers(scope).get("accept", ""))

        if url_version and accept_version and url_version != accept_version:
            await _send_json(
                send,
                406,
                {
                    "error": "api_version_conflict",
                    "detail": f"URL version {url_version} conflicts with "
                    f"Accept version {accept_version}",
                    "supported_versions": list(self.supported),
                },
            )
            return
        version = url_version or accept_version or self.default
        if version is not None and version not in self.supported:
            await _send_json(
                send,
                406,
                {
                    "error": "unsupported_api_version",
                    "detail": f"API version {version} is not supported",
                    "supported_versions": list(self.supported),
                },
            )
            return
        if version is None:
            await self.app(scope, receive, send)
            return

        scope = dict(scope)
        if url_version:
            scope["api_version_original_path"] = path
            scope["path"] = stripped_path
            scope["raw_path"] = stripped_path.encode("latin-1")
        scope["api_version"] = version
        _state(scope)["api_version"] = version

        async def send_with_version(message: Message) -> None:
            if message["type"] == "http.response.start":
                message = {
                    **message,
                    "headers": _set_response_header(
                        list(message.get("headers", [])), self.response_header, version
                    ),
                }
            await send(message)

        await self.app(scope, receive, send_with_version)


# ---------------------------------------------------------------------------
# Idempotency
# ---------------------------------------------------------------------------


@dataclass
class IdempotencyRecord:
    fingerprint: str
    status: int
    headers: list[tuple[bytes, bytes]]
    body: bytes
    expires_at: float


class IdempotencyStore(Protocol):
    """Pluggable store contract (sync; wrap async stores in an adapter)."""

    def get(self, key: str) -> IdempotencyRecord | None: ...

    def set(self, key: str, record: IdempotencyRecord, ttl: float) -> None: ...

    def delete(self, key: str) -> None: ...


class InMemoryIdempotencyStore:
    """Process-local TTL store.  Not shared across workers/processes."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._records: dict[str, IdempotencyRecord] = {}
        self._clock = clock

    def get(self, key: str) -> IdempotencyRecord | None:
        record = self._records.get(key)
        if record is None:
            return None
        if record.expires_at <= self._clock():
            del self._records[key]
            return None
        return record

    def set(self, key: str, record: IdempotencyRecord, ttl: float) -> None:
        record.expires_at = self._clock() + ttl
        self._records[key] = record

    def delete(self, key: str) -> None:
        self._records.pop(key, None)

    def __len__(self) -> int:
        return len(self._records)


class IdempotencyMiddleware:
    """``Idempotency-Key`` replay protection for POST/PUT/PATCH.

    First request with a key runs normally; its response (status < 500)
    is stored under ``method + path + key`` with a fingerprint of the
    request body.  A retry with the same key and body replays the stored
    response (plus ``Idempotency-Replayed: true``) without calling the
    app; the same key with a *different* body answers **409**.
    Requests without the header, and other methods, pass through
    untouched (the body is not even buffered).

    Limits, honestly: 5xx responses are not stored (a retry may succeed),
    and there is no in-flight locking — two concurrent duplicates can
    both execute.  Use a shared store (the ``IdempotencyStore`` protocol)
    behind multiple workers.
    """

    def __init__(
        self,
        app: ASGIApp,
        store: IdempotencyStore | None = None,
        *,
        ttl: float = 24 * 60 * 60,
        methods: Any = ("POST", "PUT", "PATCH"),
        header_name: str = "idempotency-key",
    ) -> None:
        self.app = app
        # NB: `store or ...` would discard an empty InMemory store (__len__).
        self.store: IdempotencyStore = store if store is not None else InMemoryIdempotencyStore()
        self.ttl = ttl
        self.methods = tuple(method.upper() for method in methods)
        self.header_name = header_name.lower()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http" or scope.get("method", "GET") not in self.methods:
            await self.app(scope, receive, send)
            return
        key = _headers(scope).get(self.header_name, "").strip()
        if not key:
            await self.app(scope, receive, send)
            return

        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body += message.get("body", b"")
            if not message.get("more_body", False):
                break
        request_body = bytes(body)
        fingerprint = hashlib.sha256(request_body).hexdigest()
        store_key = f"{scope.get('method')}:{scope.get('path', '/')}:{key}"

        existing = self.store.get(store_key)
        if existing is not None:
            if existing.fingerprint != fingerprint:
                await _send_json(
                    send,
                    409,
                    {
                        "error": "idempotency_key_reuse",
                        "detail": "Idempotency-Key was already used with a different body",
                    },
                )
                return
            headers = _set_response_header(existing.headers, "idempotency-replayed", "true")
            headers = [(k, v) for k, v in headers if k.lower() != b"content-length"]
            headers.append((b"content-length", str(len(existing.body)).encode("ascii")))
            await send(
                {"type": "http.response.start", "status": existing.status, "headers": headers}
            )
            await send({"type": "http.response.body", "body": existing.body})
            return

        sent_request = False

        async def replay_receive() -> Message:
            nonlocal sent_request
            if not sent_request:
                sent_request = True
                return {"type": "http.request", "body": request_body, "more_body": False}
            return {"type": "http.disconnect"}

        captured: dict[str, Any] = {"status": 500, "headers": [], "body": bytearray()}

        async def capture_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                captured["status"] = int(message["status"])
                captured["headers"] = list(message.get("headers", []))
            elif message["type"] == "http.response.body":
                captured["body"] += message.get("body", b"")
            await send(message)

        await self.app(scope, replay_receive, capture_send)
        if captured["status"] < 500:
            self.store.set(
                store_key,
                IdempotencyRecord(
                    fingerprint=fingerprint,
                    status=captured["status"],
                    headers=list(captured["headers"]),
                    body=bytes(captured["body"]),
                    expires_at=0.0,  # the store stamps the real expiry from ttl
                ),
                self.ttl,
            )


# ---------------------------------------------------------------------------
# Request IDs + structured access log
# ---------------------------------------------------------------------------

_request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "spanstack_request_id", default=None
)
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def current_request_id() -> str | None:
    """The request ID for the request being handled (contextvar)."""
    return _request_id_var.get()


class RequestIdMiddleware:
    """Propagate/generate ``X-Request-ID`` and emit a JSON access log.

    A well-formed incoming header (1-128 chars of ``[A-Za-z0-9._-]``) is
    kept; anything else is replaced with a fresh UUID4.  The ID lands in
    ``scope["request_id"]``, ``scope["state"]["request_id"]``, the
    ``current_request_id()`` contextvar and the response header.  On
    completion one structured JSON line is logged at INFO via the given
    logger (default ``spanstack.api.access``): event, request_id,
    method, path, status, duration_ms.  If the app raises, the line is
    logged with status 500 and the exception re-raised.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        header_name: str = "x-request-id",
        logger: logging.Logger | str | None = None,
        access_log: bool = True,
    ) -> None:
        self.app = app
        self.header_name = header_name.lower()
        if isinstance(logger, logging.Logger):
            self.logger = logger
        else:
            self.logger = logging.getLogger(logger or "spanstack.api.access")
        self.access_log = access_log

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        incoming = _headers(scope).get(self.header_name, "").strip()
        request_id = incoming if _REQUEST_ID_RE.match(incoming) else str(uuid.uuid4())
        scope = dict(scope)
        scope["request_id"] = request_id
        _state(scope)["request_id"] = request_id
        token = _request_id_var.set(request_id)
        status = 500
        started = time.perf_counter()
        try:

            async def send_with_id(message: Message) -> None:
                nonlocal status
                if message["type"] == "http.response.start":
                    status = int(message["status"])
                    message = {
                        **message,
                        "headers": _set_response_header(
                            list(message.get("headers", [])), self.header_name, request_id
                        ),
                    }
                await send(message)

            await self.app(scope, receive, send_with_id)
        finally:
            if self.access_log:
                self.logger.info(
                    json.dumps(
                        {
                            "event": "http_access",
                            "request_id": request_id,
                            "method": scope.get("method", "GET"),
                            "path": scope.get("path", "/"),
                            "status": status,
                            "duration_ms": round((time.perf_counter() - started) * 1000, 3),
                        }
                    )
                )
            _request_id_var.reset(token)
