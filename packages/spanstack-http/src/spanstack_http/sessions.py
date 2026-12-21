# Signed-cookie session tokens: base64url(json).expiry.hmac_sha256.
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any

DEFAULT_SESSION_MAX_AGE = 14 * 24 * 60 * 60  # 14 days, in seconds


def _secret_bytes(secret: str | bytes) -> bytes:
    raw = secret.encode("utf-8") if isinstance(secret, str) else secret
    if not raw:
        raise ValueError("session secret must not be empty")
    return raw


def _sign(payload: str, secret: str | bytes) -> str:
    digest = hmac.new(_secret_bytes(secret), payload.encode("ascii"), hashlib.sha256)
    return base64.urlsafe_b64encode(digest.digest()).decode("ascii").rstrip("=")


def sign_session(
    data: dict[str, Any],
    secret: str | bytes,
    max_age: int = DEFAULT_SESSION_MAX_AGE,
    now: float | None = None,
) -> str:
    """Serialise ``data`` into a signed, expiring session token."""
    issued = time.time() if now is None else now
    expiry = int(issued + max_age)
    raw = json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    payload = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    signed_part = f"{payload}.{expiry}"
    return f"{signed_part}.{_sign(signed_part, secret)}"


def load_session(
    token: str | None,
    secret: str | bytes,
    now: float | None = None,
) -> dict[str, Any] | None:
    """Verify and decode a session token.

    Returns ``None`` for a missing, malformed, tampered, or expired
    token (callers treat that as an empty session).
    """
    if not token:
        return None
    parts = token.split(".")
    if len(parts) != 3:
        return None
    payload, expiry_text, signature = parts
    signed_part = f"{payload}.{expiry_text}"
    if not hmac.compare_digest(signature, _sign(signed_part, secret)):
        return None
    try:
        expiry = int(expiry_text)
    except ValueError:
        return None
    current = time.time() if now is None else now
    if current >= expiry:
        return None
    try:
        padded = payload + "=" * (-len(payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    except (ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None
