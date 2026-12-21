"""Stripe-Signature webhook verification + idempotent event handling.

Signature scheme (Stripe's documented one): header
``t=<unix>,v1=<hex hmac>`` where the HMAC-SHA256 is over
``"<t>.<raw payload>"`` keyed with the endpoint secret (``whsec_...``).
Always verify against the *raw* request body, never re-serialized JSON.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from collections.abc import Callable
from typing import Any

from .errors import InvalidRequestError, WebhookVerificationError
from .models import Event

DEFAULT_TOLERANCE = 300  # seconds, Stripe's default


def _payload_bytes(payload: bytes | str) -> bytes:
    return payload.encode() if isinstance(payload, str) else payload


def sign_payload(payload: bytes | str, secret: str, timestamp: int | None = None) -> str:
    """Build a Stripe-Signature header (for tests/fixtures/local dev)."""
    ts = int(time.time()) if timestamp is None else int(timestamp)
    signed = f"{ts}.".encode() + _payload_bytes(payload)
    signature = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    return f"t={ts},v1={signature}"


def verify_stripe_signature(
    payload: bytes | str,
    signature_header: str,
    secret: str,
    *,
    tolerance: int = DEFAULT_TOLERANCE,
    now: int | None = None,
) -> int:
    """Verify a Stripe-Signature header; returns the signature timestamp."""
    if not signature_header:
        raise WebhookVerificationError("missing Stripe-Signature header")
    if not secret:
        raise WebhookVerificationError("missing webhook secret")
    timestamp: int | None = None
    signatures: list[str] = []
    for part in signature_header.split(","):
        key, _, value = part.strip().partition("=")
        if key == "t":
            try:
                timestamp = int(value)
            except ValueError:
                raise WebhookVerificationError("bad timestamp in signature header") from None
        elif key == "v1":
            signatures.append(value)
    if timestamp is None or not signatures:
        raise WebhookVerificationError("signature header needs t= and v1=")
    current = int(time.time()) if now is None else now
    if tolerance and abs(current - timestamp) > tolerance:
        raise WebhookVerificationError(
            f"timestamp {timestamp} outside {tolerance}s tolerance of {current}"
        )
    signed = f"{timestamp}.".encode() + _payload_bytes(payload)
    expected = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    if not any(hmac.compare_digest(expected, sig) for sig in signatures):
        raise WebhookVerificationError("signature mismatch")
    return timestamp


class EventStore:
    """Dedupe store for processed event ids (in-memory; swap for DB/Redis).

    ``claim`` is the idempotency primitive: it returns True exactly once
    per event id, so retried webhook deliveries are safely ignored.
    """

    def __init__(self, max_size: int | None = None) -> None:
        self._seen: dict[str, int] = {}
        self._max_size = max_size

    def claim(self, event_id: str) -> bool:
        if event_id in self._seen:
            return False
        self._seen[event_id] = int(time.time())
        if self._max_size and len(self._seen) > self._max_size:
            oldest = min(self._seen, key=self._seen.get)  # type: ignore[arg-type]
            del self._seen[oldest]
        return True

    def __contains__(self, event_id: str) -> bool:
        return event_id in self._seen

    def __len__(self) -> int:
        return len(self._seen)


Handler = Callable[[Event], Any]


class WebhookHandler:
    """Verify -> parse -> dedupe -> dispatch to handlers by event type."""

    def __init__(
        self, secret: str, store: EventStore | None = None, *, tolerance: int = DEFAULT_TOLERANCE
    ) -> None:
        self._secret = secret
        self.store = store or EventStore()
        self._tolerance = tolerance
        self._handlers: dict[str, list[Handler]] = {}

    def on(self, event_type: str, handler: Handler | None = None) -> Any:
        """Register a handler; usable as ``@handler.on("invoice.paid")``."""

        def register(fn: Handler) -> Handler:
            self._handlers.setdefault(event_type, []).append(fn)
            return fn

        return register(handler) if handler is not None else register

    def handle(
        self, payload: bytes | str, signature_header: str, *, now: int | None = None
    ) -> tuple[Event, bool]:
        """Process one delivery. Returns ``(event, processed)`` where
        ``processed`` is False for a duplicate (already-seen) event id."""
        verify_stripe_signature(
            payload, signature_header, self._secret, tolerance=self._tolerance, now=now
        )
        try:
            data = json.loads(_payload_bytes(payload))
        except ValueError as exc:
            raise InvalidRequestError("webhook payload is not valid JSON") from exc
        event = Event.from_dict(data)
        if not self.store.claim(event.id):
            return event, False
        for fn in self._handlers.get(event.type, []) + self._handlers.get("*", []):
            fn(event)
        return event, True
