# Milestone 10 monitoring hooks: metrics, Prometheus exposition, middleware.
import pytest
from spanstack_runtime import (
    MetricsRegistry,
    RequestMetricsMiddleware,
    TraceIdMiddleware,
    get_trace_id,
    mount_observability,
    observability_app,
)


def test_registry_counter_gauge_histogram_prometheus():
    registry = MetricsRegistry()
    requests = registry.counter("http_requests_total", "Requests")
    requests.inc(method="GET", status="200")
    requests.inc(2, method="GET", status="200")
    requests.inc(method="POST", status="500")
    gauge = registry.gauge("in_flight")
    gauge.set(3)
    gauge.inc()
    gauge.dec(2)
    histogram = registry.histogram("latency_seconds", buckets=(0.1, 0.5))
    histogram.observe(0.05)
    histogram.observe(0.3)
    histogram.observe(2.0)

    text = registry.render()
    assert "# TYPE http_requests_total counter" in text
    assert 'http_requests_total{method="GET",status="200"} 3' in text
    assert "in_flight 2" in text
    assert 'latency_seconds_bucket{le="0.1"} 1' in text
    assert 'latency_seconds_bucket{le="+Inf"} 3' in text
    assert "latency_seconds_count 3" in text
    with pytest.raises(TypeError):
        registry.gauge("http_requests_total")
    with pytest.raises(ValueError):
        requests.inc(-1)


async def call_asgi(app, path="/", headers=None, method="GET"):
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "query_string": b"",
        "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()],
    }
    messages = []

    async def receive():
        return {"type": "http.request", "body": b""}

    async def send(message):
        messages.append(message)

    await app(scope, receive, send)
    status = next(m["status"] for m in messages if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    response_headers = {
        k.decode(): v.decode()
        for m in messages
        if m["type"] == "http.response.start"
        for k, v in m.get("headers", [])
    }
    return status, body, response_headers


async def test_observability_endpoints_and_readiness():
    registry = MetricsRegistry()
    registry.counter("jobs_total").inc()
    app = observability_app(
        registry,
        readiness_checks={"db": lambda: True, "cache": lambda: False},
    )
    status, body, _ = await call_asgi(app, "/metrics")
    assert status == 200 and b"jobs_total 1" in body
    status, body, _ = await call_asgi(app, "/health/live")
    assert status == 200 and b'"live"' in body
    status, body, _ = await call_asgi(app, "/health/ready")
    assert status == 503 and b'"cache":"failed"' in body
    status, _, _ = await call_asgi(app, "/nope")
    assert status == 404

    async def ok_check():
        return True

    ready_app = observability_app(registry, readiness_checks={"db": ok_check})
    status, body, _ = await call_asgi(ready_app, "/health/ready")
    assert status == 200 and b'"ready"' in body


async def test_mount_observability_delegates_other_paths():
    async def inner(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"app"})

    app = mount_observability(inner, MetricsRegistry())
    assert (await call_asgi(app, "/"))[1] == b"app"
    assert (await call_asgi(app, "/health/live"))[0] == 200


async def test_trace_id_and_request_metrics_middleware():
    registry = MetricsRegistry()
    seen = {}

    async def inner(scope, receive, send):
        seen["trace"] = get_trace_id()
        await send({"type": "http.response.start", "status": 201, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    app = TraceIdMiddleware(RequestMetricsMiddleware(inner, registry))
    status, _, headers = await call_asgi(app, "/items", headers={"x-request-id": "abc-123"})
    assert status == 201
    assert headers["x-request-id"] == "abc-123"
    assert seen["trace"] == "abc-123"
    assert get_trace_id() is None  # contextvar reset after request

    _, _, headers = await call_asgi(app, "/items")
    assert headers["x-request-id"]  # generated when absent

    text = registry.render()
    assert 'spanstack_http_requests_total{method="GET",path="/items",status="201"} 2' in text
    assert "spanstack_http_request_duration_seconds_count" in text
    assert 'spanstack_http_requests_in_flight{method="GET"} 0' in text
