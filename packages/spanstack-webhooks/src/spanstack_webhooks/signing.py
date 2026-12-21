"""HMAC-SHA256 signing and inbound verification for webhook payloads.

Scheme (Stripe-style, jurisdiction-neutral): the signed content is
``"<unix_timestamp>.<raw_body>"`` and the signature header value is
``"t=<unix_timestamp>,v1=<hex hmac-sha256>"``. Verification compares in
constant time and rejects timestamps outside a tolerance window, which is
the replay protection. Multiple secrets may be supplied for verification
(secret rotation); signing always uses one secret.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from collections.abc import Iterable
from datetime import datetime

from .errors import ReplayError, SignatureVerificationError

SIGNATURE_HEADER = "X-Spanstack-Signature"
TIMESTAMP_HEADER = "X-Spanstack-Timestamp"
EVENT_HEADER = "X-Spanstack-Event"
DELIVERY_HEADER = "X-Spanstack-Delivery"

DEFAULT_TOLERANCE_SECONDS = 300


def _secret_bytes(secret: str | bytes) -> bytes:
    if isinstance(secret, bytes):
        raw = secret
    elif isinstance(secret, str):
        raw = secret.encode("utf-8")
    else:
        raise SignatureVerificationError(f"secret must be str or bytes, got {secret!r}")
    if not raw:
        raise SignatureVerificationError("secret must not be empty")
    return raw


def _body_bytes(body: bytes | str) -> bytes:
    if isinstance(body, bytes):
        return body
    if isinstance(body, str):
        return body.encode("utf-8")
    raise SignatureVerificationError(f"body must be bytes or str, got {type(body).__name__}")


def compute_signature(secret: str | bytes, body: bytes | str, timestamp: int) -> str:
    """Hex HMAC-SHA256 of ``"<timestamp>.<body>"`` under ``secret``."""
    signed = str(int(timestamp)).encode("ascii") + b"." + _body_bytes(body)
    return hmac.new(_secret_bytes(secret), signed, hashlib.sha256).hexdigest()


def sign_payload(secret: str | bytes, body: bytes | str, timestamp: int) -> str:
    """Signature header value: ``t=<timestamp>,v1=<hex>``."""
    ts = int(timestamp)
    return f"t={ts},v1={compute_signature(secret, body, ts)}"


def build_headers(
    secret: str | bytes,
    body: bytes | str,
    *,
    event_type: str,
    delivery_id: str,
    timestamp: int,
) -> dict[str, str]:
    """All outbound headers for one delivery attempt."""
    ts = int(timestamp)
    return {
        "Content-Type": "application/json",
        EVENT_HEADER: event_type,
        DELIVERY_HEADER: delivery_id,
        TIMESTAMP_HEADER: str(ts),
        SIGNATURE_HEADER: sign_payload(secret, body, ts),
    }


def _parse_signature_header(header: str) -> tuple[int, list[str]]:
    if not isinstance(header, str) or not header.strip():
        raise SignatureVerificationError("signature header is missing or empty")
    timestamp: int | None = None
    signatures: list[str] = []
    for part in header.split(","):
        key, sep, value = part.strip().partition("=")
        if not sep:
            raise SignatureVerificationError(f"malformed signature header part: {part!r}")
        if key == "t":
            try:
                timestamp = int(value)
            except ValueError:
                raise SignatureVerificationError(
                    f"malformed signature timestamp: {value!r}"
                ) from None
        elif key == "v1" and value:
            signatures.append(value)
        # Unknown keys are ignored so the scheme can grow (e.g. a future v2).
    if timestamp is None:
        raise SignatureVerificationError("signature header has no t= timestamp")
    if not signatures:
        raise SignatureVerificationError("signature header has no v1= signature")
    return timestamp, signatures


def verify_signature(
    secret: str | bytes | Iterable[str | bytes],
    body: bytes | str,
    signature_header: str,
    *,
    timestamp_header: str | int | None = None,
    tolerance_seconds: int = DEFAULT_TOLERANCE_SECONDS,
    now: float | datetime | None = None,
) -> int:
    """Verify an inbound webhook; return its unix timestamp on success.

    ``secret`` may be one secret or several (rotation: any match passes).
    Raises :class:`ReplayError` when the timestamp is outside
    ``tolerance_seconds`` of ``now`` (pass ``tolerance_seconds=0`` to disable
    the freshness check -- not recommended), and
    :class:`SignatureVerificationError` for anything else wrong. Comparison
    is constant-time via :func:`hmac.compare_digest`.
    """
    if tolerance_seconds < 0:
        raise SignatureVerificationError("tolerance_seconds must be >= 0")
    timestamp, presented = _parse_signature_header(signature_header)
    if timestamp_header is not None:
        try:
            header_ts = int(timestamp_header)
        except (TypeError, ValueError):
            raise SignatureVerificationError(
                f"malformed timestamp header: {timestamp_header!r}"
            ) from None
        if header_ts != timestamp:
            raise SignatureVerificationError("timestamp header does not match signature t=")
    if tolerance_seconds:
        if now is None:
            now_ts = time.time()
        elif isinstance(now, datetime):
            if now.tzinfo is None:
                raise SignatureVerificationError("now must be timezone-aware")
            now_ts = now.timestamp()
        else:
            now_ts = float(now)
        if abs(now_ts - timestamp) > tolerance_seconds:
            raise ReplayError(
                f"timestamp {timestamp} is outside the {tolerance_seconds}s "
                "tolerance window (possible replay)"
            )
    if isinstance(secret, (str, bytes)):
        secrets: list[str | bytes] = [secret]
    else:
        secrets = list(secret)
    if not secrets:
        raise SignatureVerificationError("at least one secret is required")
    body_bytes = _body_bytes(body)
    for candidate in secrets:
        expected = compute_signature(candidate, body_bytes, timestamp)
        for given in presented:
            if hmac.compare_digest(expected, given):
                return timestamp
    raise SignatureVerificationError("signature does not match")


def is_valid_signature(
    secret: str | bytes | Iterable[str | bytes],
    body: bytes | str,
    signature_header: str,
    **kwargs: object,
) -> bool:
    """Boolean form of :func:`verify_signature` (never raises for bad input)."""
    try:
        verify_signature(secret, body, signature_header, **kwargs)  # type: ignore[arg-type]
    except SignatureVerificationError:
        return False
    return True
