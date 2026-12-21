# JWT (HS256 only) issue/verify, stdlib-only.
#
# The algorithm is pinned: tokens whose header says anything other
# than HS256 (including "none") are rejected before signature
# checking, and signatures are compared in constant time.
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid
from typing import Any


class TokenError(Exception):
    """Base class for token verification failures."""


class ExpiredTokenError(TokenError):
    pass


class InvalidTokenError(TokenError):
    pass


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64decode(text: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (ValueError, UnicodeEncodeError) as exc:
        raise InvalidTokenError("Malformed token encoding") from exc


def _secret_bytes(secret: str | bytes) -> bytes:
    raw = secret.encode("utf-8") if isinstance(secret, str) else bytes(secret)
    if not raw:
        raise ValueError("JWT secret must not be empty")
    return raw


def encode_jwt(
    payload: dict[str, Any],
    secret: str | bytes,
    *,
    expires_in: int | None = 3600,
    now: float | None = None,
    not_before_delay: int = 0,
) -> str:
    """Sign ``payload`` as an HS256 JWT, adding iat/nbf/exp/jti claims."""
    issued = int(time.time() if now is None else now)
    claims: dict[str, Any] = dict(payload)
    claims.setdefault("iat", issued)
    claims.setdefault("nbf", issued + not_before_delay)
    if expires_in is not None:
        claims["exp"] = issued + int(expires_in)
    claims.setdefault("jti", uuid.uuid4().hex)
    header = {"alg": "HS256", "typ": "JWT"}
    signing_input = ".".join(
        [
            _b64encode(json.dumps(header, separators=(",", ":")).encode()),
            _b64encode(json.dumps(claims, separators=(",", ":"), default=str).encode()),
        ]
    )
    signature = hmac.new(
        _secret_bytes(secret), signing_input.encode("ascii"), hashlib.sha256
    ).digest()
    return f"{signing_input}.{_b64encode(signature)}"


def decode_jwt(
    token: str,
    secret: str | bytes,
    *,
    now: float | None = None,
    leeway: int = 0,
    require_exp: bool = True,
) -> dict[str, Any]:
    """Verify signature + exp/nbf and return the claims.

    Raises InvalidTokenError / ExpiredTokenError; never returns
    unverified claims.
    """
    if not token or not isinstance(token, str):
        raise InvalidTokenError("Missing token")
    parts = token.split(".")
    if len(parts) != 3:
        raise InvalidTokenError("Malformed token")
    header_b64, payload_b64, signature_b64 = parts
    try:
        header = json.loads(_b64decode(header_b64))
        claims = json.loads(_b64decode(payload_b64))
    except (ValueError, UnicodeDecodeError) as exc:
        raise InvalidTokenError("Malformed token") from exc
    if not isinstance(header, dict) or header.get("alg") != "HS256":
        raise InvalidTokenError("Unsupported token algorithm")
    if header.get("typ") not in (None, "JWT"):
        raise InvalidTokenError("Unsupported token type")
    if not isinstance(claims, dict):
        raise InvalidTokenError("Malformed token payload")
    signing_input = f"{header_b64}.{payload_b64}"
    expected = hmac.new(
        _secret_bytes(secret), signing_input.encode("ascii"), hashlib.sha256
    ).digest()
    provided = _b64decode(signature_b64)
    if not hmac.compare_digest(provided, expected):
        raise InvalidTokenError("Invalid token signature")
    current = time.time() if now is None else now
    exp = claims.get("exp")
    if exp is None:
        if require_exp:
            raise InvalidTokenError("Token has no expiry")
    elif not isinstance(exp, (int, float)) or current > float(exp) + leeway:
        raise ExpiredTokenError("Token has expired")
    nbf = claims.get("nbf")
    if nbf is not None and (not isinstance(nbf, (int, float)) or current + leeway < float(nbf)):
        raise InvalidTokenError("Token is not yet valid")
    iat = claims.get("iat")
    if iat is not None and not isinstance(iat, (int, float)):
        raise InvalidTokenError("Malformed issued-at claim")
    return claims


def hash_token(token: str) -> str:
    """SHA-256 hex digest for storing opaque tokens at rest."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_opaque_token(prefix: str = "", *, nbytes: int = 48) -> str:
    return prefix + secrets.token_urlsafe(nbytes)
