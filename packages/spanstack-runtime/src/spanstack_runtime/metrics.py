# Monitoring hooks (Milestone 10, runtime scope): metrics registry with
# Prometheus text exposition, /metrics + health endpoint helpers, request
# metrics middleware and trace-id propagation.
#
# PLANNED (not in this milestone): OpenTelemetry export, distributed
# tracing spans, log/metric correlation beyond trace-id, alerting rules.
from __future__ import annotations

import asyncio
import contextvars
import threading
import time
import uuid
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

Labels = tuple[tuple[str, str], ...]

DEFAULT_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)


def _label_key(labels: dict[str, str] | None) -> Labels:
    if not labels:
        return ()
    return tuple(sorted((str(k), str(v)) for k, v in labels.items()))


def _format_labels(labels: Labels, extra: tuple[str, str] | None = None) -> str:
    items = list(labels)
    if extra is not None:
        items.append(extra)
    if not items:
        return ""

    def escape(value: str) -> str:
        return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")

    rendered = ",".join(f'{name}="{escape(value)}"' for name, value in items)
    return "{" + rendered + "}"


def _format_value(value: float) -> str:
    if value == int(value) and abs(value) < 1e15:
        return str(int(value))
    return repr(value)


class Counter:
    """Monotonically increasing counter, optionally labelled."""

    def __init__(self, name: str, help_text: str = "") -> None:
        self.name = name
        self.help = help_text
        self._values: dict[Labels, float] = {}
        self._lock = threading.Lock()

    def inc(self, amount: float = 1.0, **labels: str) -> None:
        if amount < 0:
            raise ValueError("counter can only increase")
        key = _label_key(labels)
        with self._lock:
            self._values[key] = self._values.get(key, 0.0) + amount

    def value(self, **labels: str) -> float:
        with self._lock:
            return self._values.get(_label_key(labels), 0.0)

    def render(self) -> list[str]:
        lines = []
        if self.help:
            lines.append(f"# HELP {self.name} {self.help}")
        lines.append(f"# TYPE {self.name} counter")
        with self._lock:
            items = sorted(self._values.items())
        for labels, value in items:
            lines.append(f"{self.name}{_format_labels(labels)} {_format_value(value)}")
        return lines


class Gauge:
    """Value that can go up and down, optionally labelled."""

    def __init__(self, name: str, help_text: str = "") -> None:
        self.name = name
        self.help = help_text
        self._values: dict[Labels, float] = {}
        self._lock = threading.Lock()

    def set(self, value: float, **labels: str) -> None:
        with self._lock:
            self._values[_label_key(labels)] = float(value)

    def inc(self, amount: float = 1.0, **labels: str) -> None:
        key = _label_key(labels)
        with self._lock:
            self._values[key] = self._values.get(key, 0.0) + amount

    def dec(self, amount: float = 1.0, **labels: str) -> None:
        self.inc(-amount, **labels)

    def value(self, **labels: str) -> float:
        with self._lock:
            return self._values.get(_label_key(labels), 0.0)

    def render(self) -> list[str]:
        lines = []
        if self.help:
            lines.append(f"# HELP {self.name} {self.help}")
        lines.append(f"# TYPE {self.name} gauge")
        with self._lock:
            items = sorted(self._values.items())
        for labels, value in items:
            lines.append(f"{self.name}{_format_labels(labels)} {_format_value(value)}")
        return lines


class Histogram:
    """Bucketed histogram (Prometheus classic buckets), optionally labelled."""

    def __init__(
        self,
        name: str,
        help_text: str = "",
        buckets: tuple[float, ...] = DEFAULT_BUCKETS,
    ) -> None:
        self.name = name
        self.help = help_text
        self.buckets = tuple(sorted(buckets))
        self._counts: dict[Labels, list[int]] = {}
        self._sums: dict[Labels, float] = {}
        self._totals: dict[Labels, int] = {}
        self._lock = threading.Lock()

    def observe(self, value: float, **labels: str) -> None:
        key = _label_key(labels)
        with self._lock:
            counts = self._counts.setdefault(key, [0] * len(self.buckets))
            for index, bound in enumerate(self.buckets):
                if value <= bound:
                    counts[index] += 1
            self._sums[key] = self._sums.get(key, 0.0) + value
            self._totals[key] = self._totals.get(key, 0) + 1

    def count(self, **labels: str) -> int:
        with self._lock:
            return self._totals.get(_label_key(labels), 0)

    def render(self) -> list[str]:
        lines = []
        if self.help:
            lines.append(f"# HELP {self.name} {self.help}")
        lines.append(f"# TYPE {self.name} histogram")
        with self._lock:
            snapshot = [
                (labels, list(counts), self._sums[labels], self._totals[labels])
                for labels, counts in sorted(self._counts.items())
            ]
        for labels, counts, total_sum, total in snapshot:
            for bound, count in zip(self.buckets, counts, strict=True):
                lines.append(
                    f"{self.name}_bucket"
                    f"{_format_labels(labels, ('le', _format_value(bound)))} {count}"
                )
            lines.append(f"{self.name}_bucket{_format_labels(labels, ('le', '+Inf'))} {total}")
            lines.append(f"{self.name}_sum{_format_labels(labels)} {_format_value(total_sum)}")
            lines.append(f"{self.name}_count{_format_labels(labels)} {total}")
        return lines


class MetricsRegistry:
    """Thread-safe registry; ``render()`` emits Prometheus text format."""

    def __init__(self) -> None:
        self._metrics: dict[str, Counter | Gauge | Histogram] = {}
        self._lock = threading.Lock()

    def counter(self, name: str, help_text: str = "") -> Counter:
        with self._lock:
            existing = self._metrics.get(name)
            if existing is None:
                existing = Counter(name, help_text)
                self._metrics[name] = existing
            if not isinstance(existing, Counter):
                raise TypeError(f"metric {name!r} already registered as another type")
            return existing

    def gauge(self, name: str, help_text: str = "") -> Gauge:
        with self._lock:
            existing = self._metrics.get(name)
            if existing is None:
                existing = Gauge(name, help_text)
                self._metrics[name] = existing
            if not isinstance(existing, Gauge):
                raise TypeError(f"metric {name!r} already registered as another type")
            return existing

    def histogram(
        self,
        name: str,
        help_text: str = "",
        buckets: tuple[float, ...] = DEFAULT_BUCKETS,
    ) -> Histogram:
        with self._lock:
            existing = self._metrics.get(name)
            if existing is None:
                existing = Histogram(name, help_text, buckets)
                self._metrics[name] = existing
            if not isinstance(existing, Histogram):
                raise TypeError(f"metric {name!r} already registered as another type")
            return existing

    def render(self) -> str:
        with self._lock:
            metrics = [self._metrics[name] for name in sorted(self._metrics)]
        lines: list[str] = []
        for metric in metrics:
            lines.extend(metric.render())
        return "\n".join(lines) + ("\n" if lines else "")


default_registry = MetricsRegistry()

# -- Trace-id propagation ----------------------------------------------------

_trace_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "spanstack_trace_id", default=None
)


def get_trace_id() -> str | None:
    return _trace_id.get()


def set_trace_id(value: str | None) -> contextvars.Token[str | None]:
    return _trace_id.set(value)


class TraceIdMiddleware:
    """Propagate ``x-request-id`` (or ``x-trace-id``) in/out + contextvar."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        header: str = "x-request-id",
        accept_headers: tuple[str, ...] = ("x-request-id", "x-trace-id"),
    ) -> None:
        self.app = app
        self.header = header.lower()
        self.accept_headers = tuple(h.lower() for h in accept_headers)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        incoming = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers", [])
        }
        trace_id = next(
            (incoming[h] for h in self.accept_headers if incoming.get(h)),
            uuid.uuid4().hex,
        )
        token = _trace_id.set(trace_id)
        scope["spanstack.trace_id"] = trace_id

        async def send_with_trace(message: Message) -> None:
            if message["type"] in ("http.response.start", "websocket.accept"):
                headers = list(message.get("headers", []))
                if not any(k.lower() == self.header.encode() for k, _v in headers):
                    headers.append((self.header.encode(), trace_id.encode()))
                    message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_trace)
        finally:
            _trace_id.reset(token)


class RequestMetricsMiddleware:
    """HTTP request count + latency histogram + in-flight gauge.

    Labels: method, status, and path template when the router provides one
    (``scope["route_path"]``/``scope["spanstack.route"]``), else the raw path.
    Raw paths can explode label cardinality — prefer route templates.
    """

    def __init__(self, app: ASGIApp, registry: MetricsRegistry | None = None) -> None:
        self.app = app
        self.registry = registry or default_registry
        self.requests = self.registry.counter(
            "spanstack_http_requests_total", "HTTP requests by method/status/path"
        )
        self.latency = self.registry.histogram(
            "spanstack_http_request_duration_seconds", "HTTP request latency"
        )
        self.in_flight = self.registry.gauge(
            "spanstack_http_requests_in_flight", "HTTP requests currently being handled"
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        method = str(scope.get("method", "GET"))
        path = str(
            scope.get("route_path") or scope.get("spanstack.route") or scope.get("path", "/")
        )
        status = 500
        started = time.perf_counter()
        self.in_flight.inc(method=method)

        async def send_with_status(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, send_with_status)
        finally:
            self.in_flight.dec(method=method)
            self.requests.inc(method=method, status=str(status), path=path)
            self.latency.observe(time.perf_counter() - started, method=method, path=path)


# -- Mountable endpoints -----------------------------------------------------


async def _respond(send: Send, status: int, body: bytes, content_type: str) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", content_type.encode()),
                (b"content-length", str(len(body)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


def observability_app(
    registry: MetricsRegistry | None = None,
    *,
    readiness_checks: dict[str, Callable[[], Any]] | None = None,
    metrics_path: str = "/metrics",
    live_path: str = "/health/live",
    ready_path: str = "/health/ready",
) -> ASGIApp:
    """Standalone ASGI app serving /metrics, /health/live, /health/ready.

    Readiness checks are sync/async callables returning truthy (or raising)
    per named dependency; any failure yields 503 with per-check detail.
    """
    reg = registry or default_registry
    checks = readiness_checks or {}

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        path = str(scope.get("path", "/"))
        if path == metrics_path:
            await _respond(
                send, 200, reg.render().encode(), "text/plain; version=0.0.4; charset=utf-8"
            )
        elif path == live_path:
            await _respond(send, 200, b'{"status":"live"}', "application/json")
        elif path == ready_path:
            results: dict[str, str] = {}
            ok = True
            for name, check in checks.items():
                try:
                    outcome = check()
                    if asyncio.iscoroutine(outcome):
                        outcome = await outcome
                    results[name] = "ok" if outcome else "failed"
                    ok = ok and bool(outcome)
                except Exception as exc:  # noqa: BLE001 - health boundary
                    results[name] = f"error: {exc}"
                    ok = False
            import json

            body = json.dumps(
                {"status": "ready" if ok else "not_ready", "checks": results},
                separators=(",", ":"),
                sort_keys=True,
            ).encode()
            await _respond(send, 200 if ok else 503, body, "application/json")
        else:
            await _respond(send, 404, b'{"error":"not found"}', "application/json")

    return app


def mount_observability(
    app: ASGIApp,
    registry: MetricsRegistry | None = None,
    *,
    readiness_checks: dict[str, Callable[[], Any]] | None = None,
    paths: tuple[str, ...] = ("/metrics", "/health/live", "/health/ready"),
) -> ASGIApp:
    """Wrap ``app`` intercepting observability paths, delegating the rest."""
    endpoints = observability_app(registry, readiness_checks=readiness_checks)

    async def wrapped(scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") == "http" and str(scope.get("path", "")) in paths:
            await endpoints(scope, receive, send)
            return
        await app(scope, receive, send)

    return wrapped
