# Built-in ASGI middleware suite.
#
# Recommended ordering (outermost first, i.e. wrap in this order so the
# first listed sees the request first):
#
#   RequestLoggingMiddleware   -- id + timing for everything below
#   MaintenanceModeMiddleware  -- short-circuit before any real work
#   CORSMiddleware             -- preflight must not require auth/session
#   SecurityHeadersMiddleware  -- stamp every response, incl. errors below
#   GZipMiddleware             -- compress whatever the inner app produced
#   SessionMiddleware          -- load session before CSRF/handlers
#   CSRFMiddleware             -- needs the session/cookie context
#   RateLimitMiddleware        -- closest to the app, counts real hits
#   app
#
# All middleware pass non-HTTP scopes (e.g. lifespan) through untouched.
from __future__ import annotations

import gzip
import hashlib
import hmac
import inspect
import json
import logging
import math
import secrets
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable, Iterable
from http.cookies import SimpleCookie
from typing import Any
from urllib.parse import parse_qsl

from spanstack_http.middleware import ASGIApp, Message, Receive, Scope, Send
from spanstack_http.request import parse_multipart
from spanstack_http.response import Response, error_response
from spanstack_http.sessions import DEFAULT_SESSION_MAX_AGE, load_session, sign_session

RawHeaders = list[tuple[bytes, bytes]]


def _is_http(scope: Scope) -> bool:
    return scope.get("type") == "http"


def _header(scope: Scope, name: str) -> str | None:
    wanted = name.lower().encode("latin-1")
    for key, value in scope.get("headers", []):
        if key.lower() == wanted:
            return value.decode("latin-1")
    return None


def _cookies(scope: Scope) -> dict[str, str]:
    jar: SimpleCookie = SimpleCookie()
    header = _header(scope, "cookie")
    if header:
        jar.load(header)
    return {key: morsel.value for key, morsel in jar.items()}


def _set_header(headers: RawHeaders, name: str, value: str) -> None:
    lowered = name.lower().encode("latin-1")
    headers[:] = [(k, v) for k, v in headers if k.lower() != lowered]
    headers.append((lowered, value.encode("latin-1")))


def _add_header_if_absent(headers: RawHeaders, name: str, value: str) -> None:
    lowered = name.lower().encode("latin-1")
    if not any(k.lower() == lowered for k, _ in headers):
        headers.append((lowered, value.encode("latin-1")))


def _get_raw(headers: RawHeaders, name: str) -> str | None:
    lowered = name.lower().encode("latin-1")
    for key, value in headers:
        if key.lower() == lowered:
            return value.decode("latin-1")
    return None


def _remove_header(headers: RawHeaders, name: str) -> None:
    lowered = name.lower().encode("latin-1")
    headers[:] = [(k, v) for k, v in headers if k.lower() != lowered]


def _merge_vary(headers: RawHeaders, value: str) -> None:
    existing = _get_raw(headers, "vary")
    if existing is None:
        headers.append((b"vary", value.encode("latin-1")))
    elif value.lower() not in {part.strip().lower() for part in existing.split(",")}:
        _set_header(headers, "vary", f"{existing}, {value}")


def _path_exempt(path: str, exempt_paths: Iterable[str]) -> bool:
    for exempt in exempt_paths:
        if exempt.endswith("*"):
            if path.startswith(exempt[:-1]):
                return True
        elif path == exempt:
            return True
    return False


def _cookie_header(
    name: str,
    value: str,
    max_age: int | None = None,
    path: str = "/",
    httponly: bool = True,
    secure: bool = False,
    samesite: str | None = "lax",
) -> str:
    parts = [f"{name}={value}", f"Path={path}"]
    if max_age is not None:
        parts.append(f"Max-Age={max_age}")
    if httponly:
        parts.append("HttpOnly")
    if secure:
        parts.append("Secure")
    if samesite:
        parts.append(f"SameSite={samesite.capitalize()}")
    return "; ".join(parts)


def _injecting_send(send: Send, inject: Callable[[RawHeaders], None]) -> Send:
    """Wrap ``send`` so ``inject`` can mutate response-start headers."""

    async def wrapped(message: Message) -> None:
        if message["type"] == "http.response.start":
            headers: RawHeaders = list(message.get("headers", []))
            inject(headers)
            message = {**message, "headers": headers}
        await send(message)

    return wrapped


class CORSMiddleware:
    """Cross-Origin Resource Sharing.

    Preflight requests (OPTIONS + Origin + Access-Control-Request-Method)
    are answered directly with 204. With ``allow_credentials=True`` and
    ``allow_origins=["*"]`` the request origin is echoed instead of ``*``
    (browsers reject ``*`` on credentialed responses).
    """

    def __init__(
        self,
        app: ASGIApp,
        allow_origins: list[str] | None = None,
        allow_methods: list[str] | None = None,
        allow_headers: list[str] | None = None,
        allow_credentials: bool = False,
        max_age: int = 600,
        expose_headers: list[str] | None = None,
    ) -> None:
        self.app = app
        self.allow_origins = allow_origins if allow_origins is not None else ["*"]
        self.allow_methods = allow_methods or [
            "GET",
            "POST",
            "PUT",
            "PATCH",
            "DELETE",
            "HEAD",
            "OPTIONS",
        ]
        self.allow_headers = allow_headers or []
        self.allow_credentials = allow_credentials
        self.max_age = max_age
        self.expose_headers = expose_headers or []

    def _allowed_origin(self, origin: str) -> str | None:
        if origin in self.allow_origins:
            return origin
        if "*" in self.allow_origins:
            return origin if self.allow_credentials else "*"
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not _is_http(scope):
            await self.app(scope, receive, send)
            return
        origin = _header(scope, "origin")
        if not origin:
            await self.app(scope, receive, send)
            return
        allowed = self._allowed_origin(origin)
        is_preflight = (
            scope.get("method", "").upper() == "OPTIONS"
            and _header(scope, "access-control-request-method") is not None
        )
        if is_preflight:
            headers: dict[str, str] = {"vary": "Origin"}
            if allowed is not None:
                headers["access-control-allow-origin"] = allowed
                headers["access-control-allow-methods"] = ", ".join(self.allow_methods)
                requested = _header(scope, "access-control-request-headers")
                if "*" in self.allow_headers:
                    if requested:
                        headers["access-control-allow-headers"] = requested
                elif self.allow_headers:
                    headers["access-control-allow-headers"] = ", ".join(self.allow_headers)
                if self.allow_credentials:
                    headers["access-control-allow-credentials"] = "true"
                headers["access-control-max-age"] = str(self.max_age)
            await Response(b"", status_code=204, headers=headers)(scope, receive, send)
            return

        def inject(raw: RawHeaders) -> None:
            _merge_vary(raw, "Origin")
            if allowed is None:
                return
            _set_header(raw, "access-control-allow-origin", allowed)
            if self.allow_credentials:
                _set_header(raw, "access-control-allow-credentials", "true")
            if self.expose_headers:
                _set_header(raw, "access-control-expose-headers", ", ".join(self.expose_headers))

        await self.app(scope, receive, _injecting_send(send, inject))


class SecurityHeadersMiddleware:
    """Add defensive response headers (only when not already set)."""

    def __init__(
        self,
        app: ASGIApp,
        csp: str | None = "default-src 'self'",
        hsts: bool | int = False,
        frame_options: str | None = "DENY",
        referrer_policy: str | None = "strict-origin-when-cross-origin",
        content_type_options: bool = True,
        permissions_policy: str | None = None,
    ) -> None:
        self.app = app
        self.headers: list[tuple[str, str]] = []
        if csp:
            self.headers.append(("content-security-policy", csp))
        if hsts:
            seconds = 31536000 if hsts is True else int(hsts)
            self.headers.append(
                ("strict-transport-security", f"max-age={seconds}; includeSubDomains")
            )
        if frame_options:
            self.headers.append(("x-frame-options", frame_options))
        if referrer_policy:
            self.headers.append(("referrer-policy", referrer_policy))
        if content_type_options:
            self.headers.append(("x-content-type-options", "nosniff"))
        if permissions_policy:
            self.headers.append(("permissions-policy", permissions_policy))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not _is_http(scope):
            await self.app(scope, receive, send)
            return

        def inject(raw: RawHeaders) -> None:
            for name, value in self.headers:
                _add_header_if_absent(raw, name, value)

        await self.app(scope, receive, _injecting_send(send, inject))


class RateLimitMiddleware:
    """In-memory sliding-window rate limit (per key, default client IP).

    Over-limit requests get 429 JSON with ``Retry-After``; every response
    carries ``X-RateLimit-Limit`` / ``X-RateLimit-Remaining``.
    """

    def __init__(
        self,
        app: ASGIApp,
        limit: int = 100,
        window: float = 60,
        key_func: Callable[[Scope], str] | None = None,
        exempt_paths: list[str] | None = None,
    ) -> None:
        self.app = app
        self.limit = limit
        self.window = float(window)
        self.key_func = key_func
        self.exempt_paths = exempt_paths or []
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _key(self, scope: Scope) -> str:
        if self.key_func is not None:
            return self.key_func(scope)
        client = scope.get("client")
        return str(client[0]) if client else "unknown"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not _is_http(scope) or _path_exempt(scope.get("path", "/"), self.exempt_paths):
            await self.app(scope, receive, send)
            return
        now = time.monotonic()
        key = self._key(scope)
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            cutoff = now - self.window
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if len(hits) >= self.limit:
                retry_after = max(1, math.ceil(hits[0] + self.window - now))
                remaining = 0
                limited = True
            else:
                hits.append(now)
                retry_after = 0
                remaining = self.limit - len(hits)
                limited = False
            if not hits:
                self._hits.pop(key, None)
        if limited:
            response = error_response(
                429,
                "Too many requests",
                headers={
                    "retry-after": str(retry_after),
                    "x-ratelimit-limit": str(self.limit),
                    "x-ratelimit-remaining": "0",
                },
            )
            await response(scope, receive, send)
            return

        def inject(raw: RawHeaders) -> None:
            _set_header(raw, "x-ratelimit-limit", str(self.limit))
            _set_header(raw, "x-ratelimit-remaining", str(remaining))

        await self.app(scope, receive, _injecting_send(send, inject))


class RequestLoggingMiddleware:
    """Assign/propagate a request id and log method, path, status, time."""

    def __init__(
        self,
        app: ASGIApp,
        logger: logging.Logger | None = None,
        header: str = "x-request-id",
    ) -> None:
        self.app = app
        self.logger = logger or logging.getLogger("spanstack.http")
        self.header = header.lower()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not _is_http(scope):
            await self.app(scope, receive, send)
            return
        request_id = _header(scope, self.header) or uuid.uuid4().hex
        scope["request_id"] = request_id
        status = 500

        async def wrapped(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
                headers: RawHeaders = list(message.get("headers", []))
                _set_header(headers, self.header, request_id)
                message = {**message, "headers": headers}
            await send(message)

        started = time.perf_counter()
        try:
            await self.app(scope, receive, wrapped)
        except Exception:
            duration_ms = (time.perf_counter() - started) * 1000
            self.logger.exception(
                "%s %s 500 %.2fms id=%s",
                scope.get("method", ""),
                scope.get("path", ""),
                duration_ms,
                request_id,
            )
            raise
        duration_ms = (time.perf_counter() - started) * 1000
        self.logger.info(
            "%s %s %s %.2fms id=%s",
            scope.get("method", ""),
            scope.get("path", ""),
            status,
            duration_ms,
            request_id,
        )


_DEFAULT_GZIP_TYPES = (
    "text/",
    "application/json",
    "application/xml",
    "application/javascript",
    "application/xhtml+xml",
    "image/svg+xml",
)


def _accepts_gzip(scope: Scope) -> bool:
    header = _header(scope, "accept-encoding")
    if not header:
        return False
    for entry in header.split(","):
        token, _, params = entry.partition(";")
        if token.strip().lower() in ("gzip", "*"):
            quality = 1.0
            for param in params.split(";"):
                key, eq, value = param.partition("=")
                if eq and key.strip().lower() == "q":
                    try:
                        quality = float(value.strip())
                    except ValueError:
                        quality = 1.0
            if quality > 0:
                return True
    return False


class GZipMiddleware:
    """Compress responses with gzip when the client accepts it.

    Buffers the response body (streaming responses are collected), so
    only responses at least ``minimum_size`` bytes with a compressible
    content type are compressed; already-encoded and ``no-transform``
    responses are passed through.
    """

    def __init__(
        self,
        app: ASGIApp,
        minimum_size: int = 500,
        content_types: Iterable[str] | None = None,
    ) -> None:
        self.app = app
        self.minimum_size = minimum_size
        self.content_types = tuple(content_types) if content_types else _DEFAULT_GZIP_TYPES

    def _compressible(self, content_type: str | None) -> bool:
        if not content_type:
            return False
        media = content_type.split(";", 1)[0].strip().lower()
        return any(
            media.startswith(prefix) if prefix.endswith("/") else media == prefix
            for prefix in self.content_types
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not _is_http(scope) or not _accepts_gzip(scope):
            await self.app(scope, receive, send)
            return
        start_message: Message | None = None
        chunks: list[bytes] = []
        finished = False

        async def buffered(message: Message) -> None:
            nonlocal start_message, finished
            if message["type"] == "http.response.start":
                start_message = message
            elif message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))
                if not message.get("more_body", False):
                    finished = True
            else:
                await send(message)

        await self.app(scope, receive, buffered)
        if start_message is None:
            return
        body = b"".join(chunks)
        headers: RawHeaders = list(start_message.get("headers", []))
        status = int(start_message["status"])
        cache_control = (_get_raw(headers, "cache-control") or "").lower()
        should_compress = (
            finished
            and status not in (204, 304)
            and scope.get("method", "").upper() != "HEAD"
            and len(body) >= self.minimum_size
            and _get_raw(headers, "content-encoding") is None
            and "no-transform" not in cache_control
            and self._compressible(_get_raw(headers, "content-type"))
        )
        if should_compress:
            body = gzip.compress(body)
            _remove_header(headers, "content-length")
            _set_header(headers, "content-encoding", "gzip")
            _set_header(headers, "content-length", str(len(body)))
            _merge_vary(headers, "Accept-Encoding")
            etag = _get_raw(headers, "etag")
            if etag and not etag.startswith("W/"):
                _set_header(headers, "etag", f"W/{etag}")
        await send({**start_message, "headers": headers})
        await send({"type": "http.response.body", "body": body, "more_body": False})


class SessionMiddleware:
    """Signed-cookie sessions: ``scope["session"]`` is a plain dict.

    The cookie value is ``base64url(json).expiry.hmac_sha256`` (see
    :mod:`spanstack_http.sessions`). Tampered or expired cookies yield an
    empty session. The cookie is rewritten only when the session
    changed; emptying the session deletes the cookie.
    """

    def __init__(
        self,
        app: ASGIApp,
        secret: str | bytes,
        cookie_name: str = "spanstack_session",
        max_age: int = DEFAULT_SESSION_MAX_AGE,
        secure: bool = False,
        httponly: bool = True,
        samesite: str = "lax",
    ) -> None:
        if not secret:
            raise ValueError("SessionMiddleware requires a non-empty secret")
        self.app = app
        self.secret = secret
        self.cookie_name = cookie_name
        self.max_age = max_age
        self.secure = secure
        self.httponly = httponly
        self.samesite = samesite

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not _is_http(scope):
            await self.app(scope, receive, send)
            return
        raw_cookie = _cookies(scope).get(self.cookie_name)
        session = load_session(raw_cookie, self.secret) or {}
        scope["session"] = session
        snapshot = json.dumps(session, sort_keys=True, default=str)

        def inject(raw: RawHeaders) -> None:
            current = json.dumps(session, sort_keys=True, default=str)
            if current == snapshot and raw_cookie and load_session(raw_cookie, self.secret):
                return  # unchanged and cookie still valid
            if not session:
                if raw_cookie:
                    raw.append(
                        (
                            b"set-cookie",
                            _cookie_header(
                                self.cookie_name,
                                "",
                                max_age=0,
                                httponly=self.httponly,
                                secure=self.secure,
                                samesite=self.samesite,
                            ).encode("latin-1"),
                        )
                    )
                return
            token = sign_session(session, self.secret, max_age=self.max_age)
            raw.append(
                (
                    b"set-cookie",
                    _cookie_header(
                        self.cookie_name,
                        token,
                        max_age=self.max_age,
                        httponly=self.httponly,
                        secure=self.secure,
                        samesite=self.samesite,
                    ).encode("latin-1"),
                )
            )

        await self.app(scope, receive, _injecting_send(send, inject))


def get_csrf_token(request_or_scope: Any) -> str | None:
    """CSRF token for a Request or scope, set by CSRFMiddleware."""
    scope = getattr(request_or_scope, "scope", request_or_scope)
    if isinstance(scope, dict):
        token = scope.get("csrf_token")
        return str(token) if token else None
    return None


class CSRFMiddleware:
    """Double-submit-cookie CSRF protection.

    Safe methods receive a token cookie (when absent) and
    ``scope["csrf_token"]`` for forms. Unsafe methods must present the
    same token in the ``x-csrf-token`` header or the ``_csrf`` form
    field; the form body is buffered and replayed to the inner app.
    With ``secret`` set, tokens are HMAC-signed.
    """

    def __init__(
        self,
        app: ASGIApp,
        secret: str | bytes | None = None,
        cookie_name: str = "spanstack_csrf",
        header_name: str = "x-csrf-token",
        form_field: str = "_csrf",
        exempt_paths: list[str] | None = None,
        safe_methods: Iterable[str] = ("GET", "HEAD", "OPTIONS", "TRACE"),
        secure: bool = False,
        samesite: str = "lax",
    ) -> None:
        self.app = app
        self.secret = secret
        self.cookie_name = cookie_name
        self.header_name = header_name.lower()
        self.form_field = form_field
        self.exempt_paths = exempt_paths or []
        self.safe_methods = {method.upper() for method in safe_methods}
        self.secure = secure
        self.samesite = samesite

    def _sign(self, token: str) -> str:
        if not self.secret:
            return token
        secret = self.secret.encode() if isinstance(self.secret, str) else self.secret
        signature = hmac.new(secret, token.encode(), hashlib.sha256).hexdigest()
        return f"{token}.{signature}"

    def _valid(self, value: str | None) -> bool:
        if not value:
            return False
        if not self.secret:
            return True
        token, dot, _ = value.rpartition(".")
        return bool(dot) and hmac.compare_digest(value, self._sign(token))

    def _new_token(self) -> str:
        return self._sign(secrets.token_urlsafe(32))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not _is_http(scope):
            await self.app(scope, receive, send)
            return
        cookie_token = _cookies(scope).get(self.cookie_name)
        if not self._valid(cookie_token):
            cookie_token = None
        method = scope.get("method", "GET").upper()
        path = scope.get("path", "/")

        if method in self.safe_methods or _path_exempt(path, self.exempt_paths):
            token = cookie_token or self._new_token()
            scope["csrf_token"] = token
            if cookie_token:
                await self.app(scope, receive, send)
                return

            def inject(raw: RawHeaders) -> None:
                raw.append(
                    (
                        b"set-cookie",
                        _cookie_header(
                            self.cookie_name,
                            token,
                            httponly=False,  # JS/forms must read it (double-submit)
                            secure=self.secure,
                            samesite=self.samesite,
                        ).encode("latin-1"),
                    )
                )

            await self.app(scope, receive, _injecting_send(send, inject))
            return

        scope["csrf_token"] = cookie_token
        candidate = _header(scope, self.header_name)
        inner_receive = receive
        if candidate is None:
            content_type = (_header(scope, "content-type") or "").lower()
            if content_type.startswith(
                ("application/x-www-form-urlencoded", "multipart/form-data")
            ):
                body = b""
                while True:
                    message = await receive()
                    if message["type"] == "http.request":
                        body += message.get("body", b"")
                        if not message.get("more_body", False):
                            break
                    elif message["type"] == "http.disconnect":
                        break
                if content_type.startswith("multipart/form-data"):
                    try:
                        candidate = parse_multipart(
                            body, content_type, max_size=None, max_file_size=None
                        ).get_field(self.form_field)
                    except Exception:  # malformed body: treat as no token
                        candidate = None
                else:
                    fields = dict(
                        parse_qsl(body.decode("utf-8", errors="replace"), keep_blank_values=True)
                    )
                    candidate = fields.get(self.form_field)
                replayed = False

                async def replay() -> Message:
                    nonlocal replayed
                    if not replayed:
                        replayed = True
                        return {"type": "http.request", "body": body, "more_body": False}
                    return {"type": "http.disconnect"}

                inner_receive = replay
        if (
            not cookie_token
            or not candidate
            or not self._valid(candidate)
            or not hmac.compare_digest(candidate, cookie_token)
        ):
            await error_response(403, "CSRF token missing or invalid")(scope, receive, send)
            return
        await self.app(scope, inner_receive, send)


class MaintenanceModeMiddleware:
    """Return 503 + Retry-After while maintenance mode is enabled.

    ``enabled`` may be a bool or a callable (taking the scope, or no
    arguments; sync or async) evaluated per request. ``bypass_paths``
    (default ``["/health"]``) always pass through.
    """

    def __init__(
        self,
        app: ASGIApp,
        enabled: bool | Callable[..., Any] = True,
        retry_after: int = 3600,
        bypass_paths: list[str] | None = None,
        message: str = "Service unavailable: maintenance in progress",
    ) -> None:
        self.app = app
        self.enabled = enabled
        self.retry_after = retry_after
        self.bypass_paths = bypass_paths if bypass_paths is not None else ["/health"]
        self.message = message

    async def _is_enabled(self, scope: Scope) -> bool:
        if not callable(self.enabled):
            return bool(self.enabled)
        try:
            result = self.enabled(scope)
        except TypeError:
            result = self.enabled()
        if inspect.isawaitable(result):
            result = await result
        return bool(result)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not _is_http(scope) or _path_exempt(scope.get("path", "/"), self.bypass_paths):
            await self.app(scope, receive, send)
            return
        if await self._is_enabled(scope):
            response = error_response(
                503, self.message, headers={"retry-after": str(self.retry_after)}
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)
