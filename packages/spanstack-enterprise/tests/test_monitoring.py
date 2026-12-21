import asyncio
import json

import pytest
from spanstack_enterprise.monitoring import (
    AlertEngine,
    AlertRule,
    EmailChannel,
    FileChannel,
    LogQuery,
    SLOCalculator,
    SpanRecorder,
    StatusPage,
    TracingMiddleware,
    WebhookChannel,
    dashboard_data,
    format_traceparent,
    parse_json_lines,
    parse_traceparent,
)


def test_slo_error_budget_math():
    slo = SLOCalculator(target=0.999)
    budget = slo.error_budget(total=100_000, errors=50)
    assert budget["sli"] == pytest.approx(0.9995)
    assert budget["budget_total"] == pytest.approx(100.0)
    assert budget["budget_consumed"] == 50
    assert budget["budget_remaining"] == pytest.approx(50.0)
    assert budget["burn_rate"] == pytest.approx(0.5)
    assert slo.error_budget(0, 0)["burn_rate"] == 0.0
    with pytest.raises(ValueError):
        slo.error_budget(10, 11)
    with pytest.raises(ValueError):
        SLOCalculator(target=1.0)


def test_slo_multi_window_burn_alert():
    slo = SLOCalculator(target=0.99)
    # 1h burning fast but 5m recovered: no page.
    result = slo.check_burn_alerts({"1h": (10_000, 500), "5m": (1_000, 5)})
    assert result["alert"] is False
    assert result["burn_rates"]["1h"] == pytest.approx(5.0)
    # Both windows burning: alert, graded severity.
    result = slo.check_burn_alerts({"1h": {"total": 10_000, "errors": 1_500}, "5m": (1_000, 150)})
    assert result["alert"] is True
    assert result["severity"] == "critical"  # burn 15 >= 14.4
    assert result["worst_burn_rate"] == pytest.approx(15.0)


def test_alert_threshold_firing_and_resolved_notifications(tmp_path):
    sent = []
    log_file = tmp_path / "alerts.log"
    engine = AlertEngine(
        [AlertRule("high-cpu", "cpu", operator=">", threshold=90, window_seconds=60)],
        channels=[
            FileChannel(log_file),
            WebhookChannel(
                "https://example.invalid/hook",
                transport=lambda url, payload: sent.append((url, payload)),
            ),
        ],
    )
    transitions = engine.evaluate({"cpu": [(100.0, 95.0)]}, now=100.0)
    assert [a.status for a in transitions] == ["firing"]
    # Still firing: no re-notification.
    assert engine.evaluate({"cpu": [(110.0, 97.0)]}, now=110.0) == []
    assert len(engine.active_alerts()) == 1
    transitions = engine.evaluate({"cpu": [(120.0, 40.0)]}, now=120.0)
    assert [a.status for a in transitions] == ["resolved"]
    assert engine.active_alerts() == []
    lines = [json.loads(line) for line in log_file.read_text().splitlines()]
    assert [line["status"] for line in lines] == ["firing", "resolved"]
    assert [payload["status"] for _, payload in sent] == ["firing", "resolved"]
    assert sent[0][0] == "https://example.invalid/hook"


def test_alert_rate_of_change_and_absent_and_email():
    emails = []
    engine = AlertEngine(
        [
            AlertRule(
                "queue-growing",
                "queue",
                operator=">",
                threshold=1.0,
                window_seconds=60,
                kind="rate_of_change",
                severity="critical",
            ),
            AlertRule("no-heartbeat", "heartbeat", window_seconds=30, kind="absent"),
        ],
        channels=[
            EmailChannel(
                lambda to, subject, body: emails.append((to, subject)), to="ops@example.com"
            )
        ],
    )
    # queue 0 -> 120 in 60s = 2/s > 1/s; heartbeat missing entirely.
    transitions = engine.evaluate({"queue": [(0.0, 0.0), (60.0, 120.0)]}, now=60.0)
    assert {a.name for a in transitions} == {"queue-growing", "no-heartbeat"}
    assert all(a.status == "firing" for a in transitions)
    assert emails and emails[0][0] == "ops@example.com"
    # Heartbeat returns, queue flattens: both resolve.
    transitions = engine.evaluate(
        {"queue": [(60.0, 120.0), (90.0, 120.0)], "heartbeat": [(90.0, 1.0)]},
        now=90.0,
    )
    assert {a.name for a in transitions} == {"queue-growing", "no-heartbeat"}
    assert all(a.status == "resolved" for a in transitions)


def test_status_page():
    page = StatusPage(
        {
            "api": lambda: True,
            "db": lambda: {"status": "operational", "latency_ms": 3.5},
            "cache": lambda: (_ for _ in ()).throw(RuntimeError("conn refused")),
        }
    )
    data = page.status()
    assert data["overall"] == "degraded"
    by_name = {entry["name"]: entry for entry in data["services"]}
    assert by_name["api"]["status"] == "operational"
    assert by_name["db"]["latency_ms"] == 3.5
    assert by_name["cache"]["status"] == "down"
    assert "conn refused" in by_name["cache"]["detail"]
    rendered = page.html()
    assert "#101426" in rendered and "degraded" in rendered
    assert StatusPage({"a": lambda: True}).status()["overall"] == "operational"
    assert StatusPage({"a": lambda: False}).status()["overall"] == "down"


def test_traceparent_parse_and_format():
    header = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
    trace_id, span_id, flags = parse_traceparent(header)
    assert trace_id == "4bf92f3577b34da6a3ce929d0e0e4736"
    assert span_id == "00f067aa0ba902b7"
    assert flags == "01"
    assert format_traceparent(trace_id, span_id, flags) == header
    for invalid in (
        "",
        "garbage",
        "00-xyz-00f067aa0ba902b7-01",
        "ff-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01",
        "00-" + "0" * 32 + "-00f067aa0ba902b7-01",
        "00-4bf92f3577b34da6a3ce929d0e0e4736-" + "0" * 16 + "-01",
        "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01-extra",
        "00-4bf92f3577b34da6a3ce929d0e0e473-00f067aa0ba902b7-01",
    ):
        with pytest.raises(ValueError):
            parse_traceparent(invalid)


def test_span_recorder_and_otlp_shape():
    recorder = SpanRecorder(service_name="demo")
    with (
        recorder.start_span("outer", attributes={"k": "v", "n": 3}) as outer,
        recorder.start_span("inner") as inner,
    ):
        inner.set_attribute("ok", True)
    assert inner.trace_id == outer.trace_id
    assert inner.parent_span_id == outer.span_id
    assert outer.status == "ok" and outer.duration_ms is not None
    with pytest.raises(RuntimeError), recorder.start_span("boom"):
        raise RuntimeError("bang")
    assert recorder.spans[-1].status == "error"

    otlp = recorder.export_otlp()
    resource = otlp["resourceSpans"][0]
    assert resource["resource"]["attributes"][0]["value"]["stringValue"] == "demo"
    spans = resource["scopeSpans"][0]["spans"]
    assert {span["name"] for span in spans} == {"outer", "inner", "boom"}
    inner_otlp = next(span for span in spans if span["name"] == "inner")
    assert inner_otlp["parentSpanId"] == outer.span_id
    assert inner_otlp["traceId"] == outer.trace_id
    assert int(inner_otlp["endTimeUnixNano"]) >= int(inner_otlp["startTimeUnixNano"])
    boom = next(span for span in spans if span["name"] == "boom")
    assert boom["status"]["code"] == 2


def test_tracing_middleware_propagates_traceparent():
    recorder = SpanRecorder()

    async def app(scope, receive, send):
        assert scope["traceparent"]
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    middleware = TracingMiddleware(app, recorder=recorder)
    incoming = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/things",
        "headers": [(b"traceparent", incoming.encode())],
    }
    messages = []

    async def receive():
        return {"type": "http.request", "body": b""}

    async def send(message):
        messages.append(message)

    asyncio.run(middleware(scope, receive, send))
    headers = dict(messages[0]["headers"])
    trace_id, span_id, _ = parse_traceparent(headers[b"traceparent"].decode())
    assert trace_id == "4bf92f3577b34da6a3ce929d0e0e4736"
    assert headers[b"x-trace-id"].decode() == trace_id
    assert len(recorder.spans) == 1
    assert recorder.spans[0].parent_span_id == "00f067aa0ba902b7"
    assert recorder.spans[0].attributes["http.status_code"] == 200


def test_log_query_and_parse_json_lines():
    entries = parse_json_lines(
        '{"level": "INFO", "logger": "app.api", "message": "started", "timestamp": 100}\n'
        "\nnot json\n"
        '{"level": "ERROR", "logger": "app.db", "message": "disk full", "timestamp": 200}\n'
        '{"level": "error", "logger": "app.api", "message": "timeout", "timestamp": 300}\n'
    )
    assert len(entries) == 3
    query = LogQuery(entries)
    assert len(query.filter(level="error")) == 2
    assert len(query.filter(contains="DISK")) == 1
    assert len(query.filter(logger="app.api")) == 2
    assert len(query.filter(since=150, until=250)) == 1
    assert query.counts_by_level() == {"INFO": 1, "ERROR": 2}


def test_dashboard_data_with_runtime_registry():
    from spanstack_runtime.metrics import MetricsRegistry

    registry = MetricsRegistry()
    registry.counter("http_requests_total", "requests").inc(3)
    engine = AlertEngine([AlertRule("r", "m", threshold=1)])
    engine.evaluate({"m": [(0.0, 5.0)]}, now=0.0)
    data = dashboard_data(
        metrics_registry=registry,
        alert_engine=engine,
        slo=SLOCalculator(0.99),
        slo_total=1000,
        slo_errors=5,
    )
    assert "http_requests_total" in data["metrics"]["metric_names"]
    assert "http_requests_total" in data["metrics"]["prometheus"]
    assert data["alerts"]["rules"] == 1
    assert data["alerts"]["active"][0]["name"] == "r"
    assert data["slo"]["burn_rate"] == pytest.approx(0.5)
    assert dashboard_data()["slo"] is None
