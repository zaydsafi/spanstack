"""CSRF token helpers: HMAC-signed, optionally expiring tokens.

Tokens are stateless: ``<issued-at>.<nonce>.<hmac-sha256>`` signed with a
server-side secret. Use a per-session secret (or rotate the secret) to bind
tokens to a session; a token stays valid until ``max_age`` (if given) or
secret rotation. Verification is constant-time.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from collections.abc import Mapping
from typing import Any

from spanstack_ui import SafeString, esc

CSRF_FIELD_NAME = "csrf_token"


def _sign(secret: str, payload: str) -> str:
    return hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()


def make_csrf_token(secret: str, *, now: float | None = None) -> str:
    """Create a signed CSRF token. ``secret`` must be non-empty."""
    if not secret:
        raise ValueError("CSRF secret must be non-empty")
    issued = int(time.time() if now is None else now)
    payload = f"{issued}.{secrets.token_urlsafe(24)}"
    return f"{payload}.{_sign(secret, payload)}"


def verify_csrf_token(
    secret: str,
    token: Any,
    *,
    max_age: float | None = None,
    now: float | None = None,
) -> bool:
    """Return True iff ``token`` was signed with ``secret`` (and is fresh)."""
    if not secret or not isinstance(token, str) or not token:
        return False
    parts = token.rsplit(".", 1)
    if len(parts) != 2:
        return False
    payload, signature = parts
    if not hmac.compare_digest(signature, _sign(secret, payload)):
        return False
    if max_age is not None:
        issued_raw = payload.split(".", 1)[0]
        try:
            issued = int(issued_raw)
        except ValueError:
            return False
        current = time.time() if now is None else now
        if current - issued > max_age or issued > current + 60:
            return False
    return True


def csrf_field(token: str, *, name: str = CSRF_FIELD_NAME) -> SafeString:
    """Render the hidden CSRF input (value attribute-escaped)."""
    return SafeString(f'<input type="hidden" name="{esc(name)}" value="{esc(token)}">')


def verify_csrf_submission(
    data: Mapping[str, Any],
    secret: str,
    *,
    field_name: str = CSRF_FIELD_NAME,
    max_age: float | None = None,
) -> bool:
    """Verify the CSRF token carried in submitted form ``data``."""
    return verify_csrf_token(secret, data.get(field_name), max_age=max_age)
