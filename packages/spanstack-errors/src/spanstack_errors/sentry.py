"""Sentry-compatible envelope ingest — a documented SUBSET.

Envelope wire format (as Sentry SDKs send it): a JSON header line, then per
item a JSON item-header line (``{"type": ..., "length": N}``) followed by N
payload bytes. Supported here:

- item type ``event`` only; other items (transaction, session, attachment,
  client_report, ...) are skipped using their declared length.
- event fields: ``event_id``, ``timestamp`` (epoch or ISO-8601), ``level``,
  ``release``, ``environment``, ``message`` (string or ``{"formatted": ...}``),
  ``exception.values[0]`` (``type``/``value``/``stacktrace.frames`` with
  ``filename``/``function``/``lineno``/``module``), ``tags`` (dict or list of
  pairs), ``user``, ``contexts``, ``breadcrumbs.values``, ``fingerprint``
  (list joined into a custom grouping key; ``"{{ default }}"`` ignored).

Not supported: attachments, transactions/spans, profiles, replay, minidumps,
source-map deobfuscation, chained exceptions beyond the first value, SDK
rate-limit/backpressure responses. This is an ingest adapter for grouping
events locally, not a Sentry server.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from .fingerprint import fingerprint_for
from .models import Breadcrumb, ErrorEvent, Frame
from .tracker import ErrorTracker


class EnvelopeError(ValueError):
    pass


def parse_envelope(data: bytes) -> list[dict[str, Any]]:
    """Return the raw JSON payloads of ``event`` items in an envelope."""
    if not data.strip():
        raise EnvelopeError("empty envelope")
    lines = data.split(b"\n", 1)
    try:
        header = json.loads(lines[0])
    except (ValueError, UnicodeDecodeError) as exc:
        raise EnvelopeError(f"bad envelope header: {exc}") from exc
    if not isinstance(header, dict):
        raise EnvelopeError("envelope header must be a JSON object")
    rest = lines[1] if len(lines) > 1 else b""
    events: list[dict[str, Any]] = []
    while rest.strip():
        head, sep, body = rest.partition(b"\n")
        try:
            item_header = json.loads(head)
        except (ValueError, UnicodeDecodeError) as exc:
            raise EnvelopeError(f"bad item header: {exc}") from exc
        if not isinstance(item_header, dict) or "type" not in item_header:
            raise EnvelopeError("item header must be an object with a type")
        length = item_header.get("length")
        if isinstance(length, int):
            payload, rest = body[:length], body[length:]
            if len(payload) < length:
                raise EnvelopeError("item payload shorter than declared length")
            if rest.startswith(b"\n"):
                rest = rest[1:]
        elif sep:
            payload, rest, _ = body.partition(b"\n")
        else:
            payload, rest = body, b""
        if item_header["type"] != "event":
            continue
        try:
            event = json.loads(payload)
        except (ValueError, UnicodeDecodeError) as exc:
            raise EnvelopeError(f"bad event payload: {exc}") from exc
        if not isinstance(event, dict):
            raise EnvelopeError("event payload must be a JSON object")
        events.append(event)
    return events


def _timestamp(raw: Any) -> float:
    if isinstance(raw, (int, float)):
        return float(raw)
    if isinstance(raw, str):
        try:
            return datetime.fromisoformat(raw).timestamp()
        except ValueError:
            return 0.0
    return 0.0


def event_from_sentry(raw: dict[str, Any]) -> ErrorEvent:
    """Map one Sentry event JSON object (subset above) to an ErrorEvent."""
    exc_type, message, frames = "Message", "", []
    values = (
        ((raw.get("exception") or {}).get("values") or [])
        if isinstance(raw.get("exception"), dict)
        else []
    )
    if values and isinstance(values[0], dict):
        first = values[0]
        exc_type = str(first.get("type") or "Error")
        message = str(first.get("value") or "")
        stack = first.get("stacktrace") or {}
        for f in stack.get("frames") or []:
            if isinstance(f, dict):
                frames.append(
                    Frame(
                        filename=str(f.get("filename") or f.get("abs_path") or ""),
                        function=str(f.get("function") or ""),
                        lineno=f.get("lineno") if isinstance(f.get("lineno"), int) else None,
                        module=str(f["module"]) if f.get("module") else None,
                        context_line=str(f["context_line"]) if f.get("context_line") else None,
                    )
                )
    if not message:
        msg = raw.get("message")
        message = str(msg.get("formatted", "")) if isinstance(msg, dict) else str(msg or "")
    tags_raw = raw.get("tags") or {}
    if isinstance(tags_raw, list):
        tags = {}
        for pair in tags_raw:
            if isinstance(pair, (list, tuple)) and len(pair) == 2:
                tags[str(pair[0])] = str(pair[1])
    else:
        tags = {str(k): str(v) for k, v in dict(tags_raw).items()}
    crumbs = []
    bc = raw.get("breadcrumbs") or {}
    for b in (bc.get("values") or []) if isinstance(bc, dict) else []:
        if isinstance(b, dict):
            crumbs.append(
                Breadcrumb(
                    message=str(b.get("message", "")),
                    category=str(b.get("category", "default")),
                    level=str(b.get("level", "info")),
                    timestamp=_timestamp(b.get("timestamp")),
                    data=dict(b.get("data") or {}),
                )
            )
    custom = None
    fp = raw.get("fingerprint")
    if isinstance(fp, list) and fp and "{{ default }}" not in fp:
        custom = "\x00".join(str(p) for p in fp)
    event = ErrorEvent(
        exception_type=exc_type,
        message=message,
        fingerprint=fingerprint_for(exc_type, message, frames, custom=custom),
        level=str(raw.get("level", "error")),
        release=str(raw["release"]) if raw.get("release") else None,
        environment=str(raw["environment"]) if raw.get("environment") else None,
        frames=frames,
        tags=tags,
        user=dict(raw["user"]) if isinstance(raw.get("user"), dict) else None,
        context=dict(raw.get("contexts") or {}),
        breadcrumbs=crumbs,
    )
    if raw.get("event_id"):
        event.event_id = str(raw["event_id"]).replace("-", "")
    ts = _timestamp(raw.get("timestamp"))
    if ts:
        event.timestamp = ts
    return event


def ingest_envelope(tracker: ErrorTracker, data: bytes) -> list[ErrorEvent]:
    """Parse an envelope and capture every event item into ``tracker``."""
    return [
        tracker.capture_event_dict(event_from_sentry(e).to_dict()) for e in parse_envelope(data)
    ]
