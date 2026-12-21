# Monitoring (brief Part 15/16 support): SLOs, alerting, status page,
# W3C trace-context tracing, log querying and a dashboard data bundle.
#
# Stdlib only. External systems are duck-typed: alert channels receive
# plain dicts, the metrics registry may expose ``snapshot()``,
# ``render_prometheus()`` or ``render()`` (spanstack-runtime's
# ``MetricsRegistry`` exposes ``render()``), and webhook/email delivery
# goes through caller-supplied transport/mailer callables.
from __future__ import annotations

import html
import json
import operator
import re
import secrets
import sys
import time
import urllib.request
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

__all__ = [
    "Alert",
    "AlertEngine",
    "AlertRule",
    "ConsoleChannel",
    "EmailChannel",
    "FileChannel",
    "LogQuery",
    "SLOCalculator",
    "Span",
    "SpanRecorder",
    "StatusPage",
    "TracingMiddleware",
    "WebhookChannel",
    "dashboard_data",
    "format_traceparent",
    "parse_json_lines",
    "parse_traceparent",
]

_OPERATORS: dict[str, Callable[[float, float], bool]] = {
    ">": operator.gt,
    "<": operator.lt,
    ">=": operator.ge,
    "<=": operator.le,
    "==": operator.eq,
}


# --------------------------------------------------------------------------
# SLO / error budget
# --------------------------------------------------------------------------


class SLOCalculator:
    """Error-budget arithmetic for an availability-style SLO.

    ``target`` is the SLO as a fraction (0.999 = 99.9%). The error
    budget for ``total`` events is ``total * (1 - target)`` allowed
    errors; the burn rate is the observed error rate divided by the
    allowed rate (1.0 = budget exhausted exactly at window end).
    """

    def __init__(self, target: float = 0.999) -> None:
        if not 0.0 < target < 1.0:
            raise ValueError("target must be between 0 and 1 (exclusive)")
        self.target = float(target)

    @property
    def allowed_error_rate(self) -> float:
        return 1.0 - self.target

    def error_budget(self, total: int, errors: int) -> dict[str, Any]:
        if total < 0 or errors < 0 or errors > total:
            raise ValueError("require 0 <= errors <= total")
        error_rate = errors / total if total else 0.0
        budget_total = total * self.allowed_error_rate
        return {
            "target": self.target,
            "total": total,
            "errors": errors,
            "sli": 1.0 - error_rate,
            "error_rate": error_rate,
            "budget_total": budget_total,
            "budget_consumed": float(errors),
            "budget_remaining": budget_total - errors,
            "budget_remaining_fraction": (
                (budget_total - errors) / budget_total if budget_total else 1.0
            ),
            "burn_rate": error_rate / self.allowed_error_rate if total else 0.0,
        }

    def burn_rate(self, total: int, errors: int) -> float:
        return float(self.error_budget(total, errors)["burn_rate"])

    def check_burn_alerts(
        self,
        windows: dict[str, Any],
        threshold: float = 1.0,
    ) -> dict[str, Any]:
        """Multi-window burn-rate alert check.

        ``windows`` maps a window name (``"1h"``, ``"5m"``, ...) to
        either a ``(total, errors)`` pair or a dict with ``total`` /
        ``errors`` keys. The alert fires only when *every* window's
        burn rate exceeds ``threshold`` -- the classic fast/slow burn
        pairing (e.g. 1h + 5m) that avoids paging on a brief spike
        that has already recovered. Severity is graded from the worst
        burn rate (>= 14.4 critical, >= 6 high, >= 2 medium).
        """
        burn_rates: dict[str, float] = {}
        for name, window in windows.items():
            if isinstance(window, dict):
                total, errors = int(window["total"]), int(window["errors"])
            else:
                total, errors = int(window[0]), int(window[1])
            burn_rates[name] = self.burn_rate(total, errors)
        firing = bool(burn_rates) and all(rate > threshold for rate in burn_rates.values())
        worst = max(burn_rates.values(), default=0.0)
        if not firing:
            severity = "none"
        elif worst >= 14.4:
            severity = "critical"
        elif worst >= 6:
            severity = "high"
        elif worst >= 2:
            severity = "medium"
        else:
            severity = "low"
        return {
            "alert": firing,
            "threshold": threshold,
            "burn_rates": burn_rates,
            "worst_burn_rate": worst,
            "severity": severity,
        }

    # Descriptive alias.
    multi_window_burn_alert = check_burn_alerts


# --------------------------------------------------------------------------
# Alerting
# --------------------------------------------------------------------------


@dataclass
class AlertRule:
    """One alert rule over a metric's ``(timestamp, value)`` samples.

    Kinds: ``threshold`` compares the latest sample in the window;
    ``rate_of_change`` compares the per-second slope between the first
    and last sample in the window; ``absent`` fires when no sample
    arrived within ``window_seconds`` (threshold/operator ignored).
    """

    name: str
    metric: str
    operator: str = ">"
    threshold: float = 0.0
    window_seconds: float = 300.0
    kind: str = "threshold"
    severity: str = "warning"

    def __post_init__(self) -> None:
        if self.operator not in _OPERATORS:
            raise ValueError(f"Unknown operator {self.operator!r}")
        if self.kind not in ("threshold", "rate_of_change", "absent"):
            raise ValueError(f"Unknown alert kind {self.kind!r}")
        if self.window_seconds <= 0:
            raise ValueError("window_seconds must be positive")


@dataclass
class Alert:
    name: str
    metric: str
    severity: str
    status: str  # "firing" | "resolved"
    value: float | None
    threshold: float
    message: str
    timestamp: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "metric": self.metric,
            "severity": self.severity,
            "status": self.status,
            "value": self.value,
            "threshold": self.threshold,
            "message": self.message,
            "timestamp": self.timestamp,
        }


class ConsoleChannel:
    """Print each alert as one JSON line (default: stdout)."""

    def __init__(self, stream: TextIO | None = None) -> None:
        self.stream = stream

    def send(self, alert: dict[str, Any]) -> None:
        print(json.dumps(alert, default=str), file=self.stream or sys.stdout)


class FileChannel:
    """Append each alert as one JSON line to ``path``."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def send(self, alert: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(alert, default=str) + "\n")


class WebhookChannel:
    """POST the alert dict as JSON to ``url``.

    ``transport(url, payload)`` may be injected (tests, signed
    requests, retries); the default uses ``urllib`` with a 5s timeout.
    """

    def __init__(
        self,
        url: str,
        transport: Callable[[str, dict[str, Any]], Any] | None = None,
        timeout: float = 5.0,
    ) -> None:
        self.url = url
        self.transport = transport
        self.timeout = timeout

    def send(self, alert: dict[str, Any]) -> None:
        if self.transport is not None:
            self.transport(self.url, alert)
            return
        request = urllib.request.Request(
            self.url,
            data=json.dumps(alert, default=str).encode("utf-8"),
            headers={"content-type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            response.read()


class EmailChannel:
    """Send alerts through a ``mailer`` callable.

    With ``to`` set the mailer is called as ``mailer(to, subject,
    body)``; without it, ``mailer(subject, body)``.
    """

    def __init__(self, mailer: Callable[..., Any], to: str | None = None) -> None:
        self.mailer = mailer
        self.to = to

    def send(self, alert: dict[str, Any]) -> None:
        subject = (
            f"[{alert.get('severity', 'warning')}] {alert.get('name', 'alert')} "
            f"{alert.get('status', '')}"
        ).strip()
        body = (
            f"{alert.get('message', '')}\n\n"
            f"metric: {alert.get('metric')}\nvalue: {alert.get('value')}\n"
            f"threshold: {alert.get('threshold')}\n"
            f"timestamp: {alert.get('timestamp')}\n"
        )
        if self.to is not None:
            self.mailer(self.to, subject, body)
        else:
            self.mailer(subject, body)


class AlertEngine:
    """Stateful rule evaluation: notify on transitions only.

    ``evaluate(samples, now)`` returns the alerts that changed state
    (started firing or resolved) and sends each to every channel.
    While a rule keeps firing, later evaluations stay silent. A
    failing channel never blocks the others; failures collect in
    ``channel_errors``.
    """

    def __init__(self, rules: list[AlertRule], channels: list[Any] | None = None) -> None:
        self.rules = list(rules)
        self.channels = list(channels or [])
        self._firing: dict[str, Alert] = {}
        self.channel_errors: list[str] = []

    def active_alerts(self) -> list[dict[str, Any]]:
        return [alert.to_dict() for alert in self._firing.values()]

    def evaluate(
        self,
        samples: dict[str, list[tuple[float, float]]],
        now: float | None = None,
    ) -> list[Alert]:
        moment = time.time() if now is None else float(now)
        transitions: list[Alert] = []
        for rule in self.rules:
            firing, value = self._check(rule, samples.get(rule.metric, []), moment)
            was_firing = rule.name in self._firing
            if firing and not was_firing:
                alert = Alert(
                    name=rule.name,
                    metric=rule.metric,
                    severity=rule.severity,
                    status="firing",
                    value=value,
                    threshold=rule.threshold,
                    message=self._message(rule, value, firing=True),
                    timestamp=moment,
                )
                self._firing[rule.name] = alert
                transitions.append(alert)
                self._notify(alert)
            elif not firing and was_firing:
                alert = Alert(
                    name=rule.name,
                    metric=rule.metric,
                    severity=rule.severity,
                    status="resolved",
                    value=value,
                    threshold=rule.threshold,
                    message=self._message(rule, value, firing=False),
                    timestamp=moment,
                )
                del self._firing[rule.name]
                transitions.append(alert)
                self._notify(alert)
        return transitions

    @staticmethod
    def _message(rule: AlertRule, value: float | None, *, firing: bool) -> str:
        state = "firing" if firing else "resolved"
        if rule.kind == "absent":
            detail = f"no samples for {rule.metric} in {rule.window_seconds:g}s"
        elif rule.kind == "rate_of_change":
            detail = f"{rule.metric} rate {value} {rule.operator} {rule.threshold}/s"
        else:
            detail = f"{rule.metric}={value} {rule.operator} {rule.threshold}"
        return f"Alert {rule.name} {state}: {detail}"

    @staticmethod
    def _check(
        rule: AlertRule, series: list[tuple[float, float]], now: float
    ) -> tuple[bool, float | None]:
        points = sorted((float(ts), float(v)) for ts, v in series if float(ts) <= now)
        window = [p for p in points if p[0] >= now - rule.window_seconds]
        compare = _OPERATORS[rule.operator]
        if rule.kind == "absent":
            return (not window), (window[-1][1] if window else None)
        if not window:
            return False, None
        if rule.kind == "threshold":
            value = window[-1][1]
            return compare(value, rule.threshold), value
        # rate_of_change: per-second slope across the window.
        if len(window) < 2:
            return False, None
        (first_ts, first_value), (last_ts, last_value) = window[0], window[-1]
        if last_ts == first_ts:
            return False, None
        rate = (last_value - first_value) / (last_ts - first_ts)
        return compare(rate, rule.threshold), rate

    def _notify(self, alert: Alert) -> None:
        payload = alert.to_dict()
        for channel in self.channels:
            try:
                channel.send(payload)
            except Exception as exc:  # noqa: BLE001 - isolate channel failures
                self.channel_errors.append(f"{type(channel).__name__}: {exc}")


# --------------------------------------------------------------------------
# Status page
# --------------------------------------------------------------------------


class StatusPage:
    """Run service checks and render a branded status page.

    Each check is a callable returning ``bool``, a dict with
    ``status``/``ok`` (plus optional ``latency_ms``/``detail``), or
    raising (treated as down). Latency is measured when not supplied.
    """

    def __init__(self, services: dict[str, Callable[[], Any]], title: str = "Spanstack Status"):
        self.services = dict(services)
        self.title = title

    def status(self) -> dict[str, Any]:
        results: list[dict[str, Any]] = []
        for name, check in self.services.items():
            started = time.perf_counter()
            ok, latency_ms, detail = True, None, None
            try:
                outcome = check()
                if isinstance(outcome, dict):
                    raw_status = outcome.get("status", outcome.get("ok", True))
                    ok = raw_status in (True, "operational", "ok", "up", "healthy")
                    latency_ms = outcome.get("latency_ms")
                    detail = outcome.get("detail")
                else:
                    ok = bool(outcome)
            except Exception as exc:  # noqa: BLE001 - a failed check means down
                ok, detail = False, str(exc)
            if latency_ms is None:
                latency_ms = (time.perf_counter() - started) * 1000.0
            entry: dict[str, Any] = {
                "name": name,
                "status": "operational" if ok else "down",
                "latency_ms": round(float(latency_ms), 2),
            }
            if detail:
                entry["detail"] = str(detail)
            results.append(entry)
        if not results:
            overall = "unknown"
        elif all(entry["status"] == "operational" for entry in results):
            overall = "operational"
        elif any(entry["status"] == "operational" for entry in results):
            overall = "degraded"
        else:
            overall = "down"
        return {
            "overall": overall,
            "services": results,
            "checked_at": datetime.now(UTC).isoformat(),
        }

    def html(self) -> str:
        data = self.status()
        colors = {
            "operational": "#06B6D4",
            "degraded": "#F59E0B",
            "down": "#F87171",
            "unknown": "#94A3B8",
        }
        rows = (
            "".join(
                "<tr>"
                f"<td>{html.escape(entry['name'])}</td>"
                f'<td style="color:{colors.get(entry["status"], "#F8FAFC")}">'
                f"{html.escape(entry['status'])}</td>"
                f"<td>{entry['latency_ms']} ms</td>"
                f"<td>{html.escape(str(entry.get('detail', '')))}</td></tr>"
                for entry in data["services"]
            )
            or '<tr><td colspan="4">No services configured.</td></tr>'
        )
        overall = data["overall"]
        return (
            '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
            f"<title>{html.escape(self.title)}</title><style>"
            "body{background:#101426;color:#F8FAFC;font-family:Inter,system-ui,sans-serif;"
            "margin:2rem}h1{font-family:'Space Grotesk',sans-serif}"
            "table{border-collapse:collapse}th,td{border:1px solid #2a3160;"
            "padding:.5rem .9rem;text-align:left}th{color:#8B5CF6}"
            f".overall{{color:{colors.get(overall, '#F8FAFC')};font-size:1.2rem}}"
            "</style></head><body>"
            f"<h1>{html.escape(self.title)}</h1>"
            f'<p class="overall">Overall: {html.escape(overall)}</p>'
            "<table><thead><tr><th>Service</th><th>Status</th><th>Latency</th>"
            f"<th>Detail</th></tr></thead><tbody>{rows}</tbody></table>"
            f"<p>Checked at {html.escape(data['checked_at'])}</p>"
            "</body></html>"
        )


# --------------------------------------------------------------------------
# Tracing (W3C traceparent + in-process span recorder + OTLP export shape)
# --------------------------------------------------------------------------

_HEX = re.compile(r"^[0-9a-f]+$")


def parse_traceparent(header: str) -> tuple[str, str, str]:
    """Parse a W3C ``traceparent`` header into (trace_id, span_id, flags).

    Raises ``ValueError`` for anything malformed: wrong part count for
    version ``00``, non-hex or wrong-length ids, all-zero ids, or the
    reserved version ``ff``.
    """
    if not isinstance(header, str):
        raise ValueError("traceparent must be a string")
    parts = header.strip().lower().split("-")
    if len(parts) < 4:
        raise ValueError(f"Invalid traceparent {header!r}: expected version-trace-span-flags")
    version, trace_id, span_id, flags = parts[0], parts[1], parts[2], parts[3]
    if len(version) != 2 or not _HEX.match(version) or version == "ff":
        raise ValueError(f"Invalid traceparent version {version!r}")
    if version == "00" and len(parts) != 4:
        raise ValueError("Version 00 traceparent must have exactly 4 parts")
    if len(trace_id) != 32 or not _HEX.match(trace_id) or trace_id == "0" * 32:
        raise ValueError(f"Invalid trace id {trace_id!r}")
    if len(span_id) != 16 or not _HEX.match(span_id) or span_id == "0" * 16:
        raise ValueError(f"Invalid span id {span_id!r}")
    if len(flags) != 2 or not _HEX.match(flags):
        raise ValueError(f"Invalid trace flags {flags!r}")
    return trace_id, span_id, flags


def format_traceparent(trace_id: str, span_id: str, flags: str = "01", version: str = "00") -> str:
    header = f"{version}-{trace_id}-{span_id}-{flags}".lower()
    parse_traceparent(header)  # validate
    return header


def _new_id(hex_digits: int) -> str:
    value = secrets.token_hex(hex_digits // 2)
    while value == "0" * hex_digits:  # pragma: no cover - astronomically unlikely
        value = secrets.token_hex(hex_digits // 2)
    return value


@dataclass
class Span:
    name: str
    trace_id: str
    span_id: str
    parent_span_id: str | None = None
    start_time: float = field(default_factory=time.time)
    end_time: float | None = None
    attributes: dict[str, Any] = field(default_factory=dict)
    status: str = "unset"  # unset | ok | error

    @property
    def duration_ms(self) -> float | None:
        if self.end_time is None:
            return None
        return (self.end_time - self.start_time) * 1000.0

    def set_attribute(self, key: str, value: Any) -> None:
        self.attributes[key] = value

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "parent_span_id": self.parent_span_id,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "duration_ms": self.duration_ms,
            "attributes": dict(self.attributes),
            "status": self.status,
        }


_current_span: ContextVar[Span | None] = ContextVar("spanstack_current_span", default=None)


class SpanRecorder:
    """Record spans in-process; export them in OTLP JSON shape.

    ``start_span`` is a context manager. Parent resolution: explicit
    ``parent`` (a :class:`Span`, a ``(trace_id, span_id)`` pair, or a
    traceparent string), else the currently active span, else a new
    trace. This records and shapes data only -- shipping it to a
    collector is the caller's job.
    """

    def __init__(self, service_name: str = "spanstack") -> None:
        self.service_name = service_name
        self.spans: list[Span] = []

    def clear(self) -> None:
        self.spans.clear()

    @contextmanager
    def start_span(
        self,
        name: str,
        parent: Span | tuple[str, str] | str | None = None,
        attributes: dict[str, Any] | None = None,
    ) -> Iterator[Span]:
        trace_id: str | None = None
        parent_span_id: str | None = None
        resolved = parent if parent is not None else _current_span.get()
        if isinstance(resolved, Span):
            trace_id, parent_span_id = resolved.trace_id, resolved.span_id
        elif isinstance(resolved, tuple):
            trace_id, parent_span_id = resolved
        elif isinstance(resolved, str):
            trace_id, parent_span_id, _ = parse_traceparent(resolved)
        span = Span(
            name=name,
            trace_id=trace_id or _new_id(32),
            span_id=_new_id(16),
            parent_span_id=parent_span_id,
            attributes=dict(attributes or {}),
        )
        token = _current_span.set(span)
        try:
            yield span
        except BaseException as exc:
            span.status = "error"
            span.attributes.setdefault("exception.type", type(exc).__name__)
            raise
        else:
            if span.status == "unset":
                span.status = "ok"
        finally:
            span.end_time = time.time()
            _current_span.reset(token)
            self.spans.append(span)

    def export_otlp(self) -> dict[str, Any]:
        """OTLP/JSON-shaped dict (resourceSpans -> scopeSpans -> spans)."""
        spans = []
        for span in self.spans:
            end = span.end_time if span.end_time is not None else span.start_time
            entry: dict[str, Any] = {
                "traceId": span.trace_id,
                "spanId": span.span_id,
                "name": span.name,
                "kind": 1,  # SPAN_KIND_INTERNAL
                "startTimeUnixNano": str(int(span.start_time * 1_000_000_000)),
                "endTimeUnixNano": str(int(end * 1_000_000_000)),
                "attributes": [
                    {"key": key, "value": _otlp_value(value)}
                    for key, value in span.attributes.items()
                ],
                "status": {"code": {"ok": 1, "error": 2}.get(span.status, 0)},
            }
            if span.parent_span_id:
                entry["parentSpanId"] = span.parent_span_id
            spans.append(entry)
        return {
            "resourceSpans": [
                {
                    "resource": {
                        "attributes": [
                            {
                                "key": "service.name",
                                "value": {"stringValue": self.service_name},
                            }
                        ]
                    },
                    "scopeSpans": [
                        {
                            "scope": {"name": "spanstack-enterprise.monitoring"},
                            "spans": spans,
                        }
                    ],
                }
            ]
        }


def _otlp_value(value: Any) -> dict[str, Any]:
    if isinstance(value, bool):
        return {"boolValue": value}
    if isinstance(value, int):
        return {"intValue": str(value)}
    if isinstance(value, float):
        return {"doubleValue": value}
    return {"stringValue": str(value)}


class TracingMiddleware:
    """ASGI middleware: propagate ``traceparent`` and record a span.

    Incoming trace context (when valid) becomes the parent; the
    response carries this span's ``traceparent`` plus ``x-trace-id``.
    """

    def __init__(
        self, app: Any, recorder: SpanRecorder | None = None, service_name: str = "spanstack"
    ) -> None:
        self.app = app
        self.recorder = recorder or SpanRecorder(service_name=service_name)

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers", [])
        }
        parent: str | None = None
        incoming = headers.get("traceparent")
        if incoming:
            try:
                parse_traceparent(incoming)
                parent = incoming
            except ValueError:
                parent = None
        method = str(scope.get("method", "GET"))
        path = str(scope.get("path", "/"))
        with self.recorder.start_span(
            f"{method} {path}",
            parent=parent,
            attributes={"http.method": method, "http.route": path},
        ) as span:
            traceparent = format_traceparent(span.trace_id, span.span_id)
            scope["traceparent"] = traceparent
            scope["spanstack.trace_id"] = span.trace_id

            async def send_with_trace(message: dict[str, Any]) -> None:
                if message.get("type") == "http.response.start":
                    status = int(message.get("status", 0))
                    span.set_attribute("http.status_code", status)
                    if status >= 500:
                        span.status = "error"
                    response_headers = list(message.get("headers", []))
                    present = {k.lower() for k, _ in response_headers}
                    if b"traceparent" not in present:
                        response_headers.append((b"traceparent", traceparent.encode("latin-1")))
                    if b"x-trace-id" not in present:
                        response_headers.append((b"x-trace-id", span.trace_id.encode("latin-1")))
                    message = {**message, "headers": response_headers}
                await send(message)

            await self.app(scope, receive, send_with_trace)


# --------------------------------------------------------------------------
# Log querying
# --------------------------------------------------------------------------


def parse_json_lines(text: str) -> list[dict[str, Any]]:
    """Parse JSON-lines log text; blank/invalid lines are skipped.

    Non-object JSON values are wrapped as ``{"message": value}``.
    """
    entries: list[dict[str, Any]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            parsed = json.loads(line)
        except ValueError:
            continue
        entries.append(parsed if isinstance(parsed, dict) else {"message": parsed})
    return entries


def _entry_time(entry: dict[str, Any]) -> float | None:
    for key in ("timestamp", "ts", "time", "@timestamp"):
        value = entry.get(key)
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, str):
            try:
                return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
            except ValueError:
                continue
    return None


def _bound_time(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.timestamp()
    if isinstance(value, (int, float)):
        return float(value)
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()


class LogQuery:
    """Filter a list of structured log dicts in memory."""

    def __init__(self, entries: Iterable[dict[str, Any]]) -> None:
        self.entries = list(entries)

    def filter(
        self,
        level: str | None = None,
        contains: str | None = None,
        since: Any = None,
        until: Any = None,
        logger: str | None = None,
    ) -> list[dict[str, Any]]:
        since_ts, until_ts = _bound_time(since), _bound_time(until)
        results = []
        for entry in self.entries:
            if level is not None:
                entry_level = str(entry.get("level", entry.get("levelname", "")))
                if entry_level.lower() != level.lower():
                    continue
            if logger is not None:
                entry_logger = str(entry.get("logger", entry.get("name", "")))
                if entry_logger != logger and not entry_logger.startswith(logger + "."):
                    continue
            if contains is not None:
                haystack = str(entry.get("message", entry.get("msg", "")))
                if contains.lower() not in haystack.lower() and (
                    contains.lower() not in json.dumps(entry, default=str).lower()
                ):
                    continue
            if since_ts is not None or until_ts is not None:
                moment = _entry_time(entry)
                if moment is None:
                    continue
                if since_ts is not None and moment < since_ts:
                    continue
                if until_ts is not None and moment > until_ts:
                    continue
            results.append(entry)
        return results

    def counts_by_level(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for entry in self.entries:
            level = str(entry.get("level", entry.get("levelname", "unknown"))).upper()
            counts[level] = counts.get(level, 0) + 1
        return counts


# --------------------------------------------------------------------------
# Dashboard bundle
# --------------------------------------------------------------------------


def dashboard_data(
    metrics_registry: Any = None,
    alert_engine: AlertEngine | None = None,
    slo: SLOCalculator | None = None,
    *,
    slo_total: int | None = None,
    slo_errors: int | None = None,
) -> dict[str, Any]:
    """Bundle metrics/alerts/SLO state for the admin or studio UI.

    The registry is duck-typed: ``snapshot()`` wins, then
    ``render_prometheus()``, then ``render()`` (spanstack-runtime's
    ``MetricsRegistry``), whose Prometheus text is included verbatim
    with the metric names parsed from its HELP lines.
    """
    metrics: dict[str, Any] = {}
    if metrics_registry is not None:
        if callable(getattr(metrics_registry, "snapshot", None)):
            metrics = {"snapshot": metrics_registry.snapshot()}
        else:
            render = getattr(metrics_registry, "render_prometheus", None) or getattr(
                metrics_registry, "render", None
            )
            if callable(render):
                text = str(render())
                names = re.findall(r"^# HELP (\S+)", text, flags=re.MULTILINE)
                metrics = {"prometheus": text, "metric_names": names}
    alerts: dict[str, Any] = {"active": [], "rules": 0}
    if alert_engine is not None:
        alerts = {
            "active": alert_engine.active_alerts(),
            "rules": len(alert_engine.rules),
        }
    slo_data: dict[str, Any] | None = None
    if slo is not None:
        if slo_total is not None and slo_errors is not None:
            slo_data = slo.error_budget(slo_total, slo_errors)
        else:
            slo_data = {"target": slo.target, "allowed_error_rate": slo.allowed_error_rate}
    return {
        "metrics": metrics,
        "alerts": alerts,
        "slo": slo_data,
        "generated_at": datetime.now(UTC).isoformat(),
    }
