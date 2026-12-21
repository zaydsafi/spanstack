"""Web Push helpers: VAPID keys/JWTs (pure-stdlib P-256), subscriptions, sending.

The elliptic-curve math is implemented directly on NIST P-256 with the
standard library only, so key generation, public-key validation and ES256
VAPID JWT signing work with zero dependencies. It is *not* constant-time;
for high-value production keys prefer an audited crypto library and treat
these helpers as the dependency-free fallback.

Payload encryption (RFC 8291 ``aes128gcm``) and the actual HTTP delivery
are deliberately behind the :class:`PushSender` interface: this module
builds the request (URL, VAPID headers, JSON payload) and ships a
:class:`MockPushSender` for tests/development, but performs no network I/O.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urlsplit

# NIST P-256 (secp256r1) domain parameters.
_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
_A = _P - 3
_B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
_GX = 0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296
_GY = 0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5
_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
_G = (_GX, _GY)

MAX_PAYLOAD_BYTES = 4078  # practical Web Push payload ceiling (push services vary)


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(text: str) -> bytes:
    if not isinstance(text, str):
        raise ValueError("base64url value must be a string")
    cleaned = text.strip()
    padding = "=" * (-len(cleaned) % 4)
    try:
        return base64.urlsafe_b64decode(cleaned + padding)
    except Exception as exc:  # binascii.Error and friends
        raise ValueError(f"invalid base64url value: {text!r}") from exc


def _point_add(p1: tuple[int, int] | None, p2: tuple[int, int] | None) -> tuple[int, int] | None:
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2 and (y1 + y2) % _P == 0:
        return None
    if p1 == p2:
        slope = (3 * x1 * x1 + _A) * pow(2 * y1, -1, _P) % _P
    else:
        slope = (y2 - y1) * pow(x2 - x1, -1, _P) % _P
    x3 = (slope * slope - x1 - x2) % _P
    y3 = (slope * (x1 - x3) - y1) % _P
    return (x3, y3)


def _scalar_mult(scalar: int, point: tuple[int, int] = _G) -> tuple[int, int] | None:
    result: tuple[int, int] | None = None
    addend: tuple[int, int] | None = point
    k = scalar
    while k:
        if k & 1:
            result = _point_add(result, addend)
        addend = _point_add(addend, addend)
        k >>= 1
    return result


def _is_on_curve(x: int, y: int) -> bool:
    return (y * y - (x * x * x + _A * x + _B)) % _P == 0


def _encode_point(point: tuple[int, int]) -> bytes:
    x, y = point
    return b"\x04" + x.to_bytes(32, "big") + y.to_bytes(32, "big")


def parse_public_key(value: str | bytes) -> tuple[int, int]:
    """Parse/validate an uncompressed P-256 public key (base64url or raw bytes)."""
    raw = b64url_decode(value) if isinstance(value, str) else bytes(value)
    if len(raw) != 65 or raw[0] != 0x04:
        raise ValueError("public key must be a 65-byte uncompressed P-256 point (0x04 || X || Y)")
    x = int.from_bytes(raw[1:33], "big")
    y = int.from_bytes(raw[33:65], "big")
    if not (0 <= x < _P and 0 <= y < _P) or not _is_on_curve(x, y):
        raise ValueError("public key point is not on the P-256 curve")
    return (x, y)


def validate_vapid_public_key(value: str | bytes) -> bool:
    try:
        parse_public_key(value)
    except (ValueError, TypeError):
        return False
    return True


def _der_length(length: int) -> bytes:
    if length < 128:
        return bytes([length])
    encoded = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(encoded)]) + encoded


def _der(tag: int, content: bytes) -> bytes:
    return bytes([tag]) + _der_length(len(content)) + content


def _pem(label: str, der: bytes) -> str:
    body = base64.encodebytes(der).decode("ascii").strip()
    return f"-----BEGIN {label}-----\n{body}\n-----END {label}-----\n"


# OID 1.2.840.10045.2.1 (ecPublicKey) and 1.2.840.10045.3.1.7 (prime256v1), DER-encoded.
_OID_EC_PUBLIC_KEY = bytes.fromhex("06072a8648ce3d0201")
_OID_PRIME256V1 = bytes.fromhex("06082a8648ce3d030107")


@dataclass(frozen=True)
class VapidKeyPair:
    """A P-256 key pair for VAPID (RFC 8292). Keep ``private_key`` secret."""

    private_bytes: bytes
    public_bytes: bytes

    @classmethod
    def generate(cls) -> VapidKeyPair:
        private = secrets.randbelow(_N - 1) + 1
        return cls.from_private_bytes(private.to_bytes(32, "big"))

    @classmethod
    def from_private_bytes(cls, private_bytes: bytes) -> VapidKeyPair:
        if len(private_bytes) != 32:
            raise ValueError("private key must be 32 bytes")
        private = int.from_bytes(private_bytes, "big")
        if not 1 <= private < _N:
            raise ValueError("private key scalar out of range for P-256")
        point = _scalar_mult(private)
        assert point is not None  # private in [1, n) never yields infinity
        return cls(private_bytes=bytes(private_bytes), public_bytes=_encode_point(point))

    @classmethod
    def from_private_b64url(cls, private_key: str) -> VapidKeyPair:
        return cls.from_private_bytes(b64url_decode(private_key))

    @property
    def private_key(self) -> str:
        """Base64url private key (store in secrets, never ship to browsers)."""
        return b64url_encode(self.private_bytes)

    @property
    def public_key(self) -> str:
        """Base64url public key; also the browser ``applicationServerKey``."""
        return b64url_encode(self.public_bytes)

    application_server_key = public_key

    def private_pem(self) -> str:
        """SEC1 ``EC PRIVATE KEY`` PEM (interoperable with OpenSSL/py-vapid)."""
        inner = (
            _der(0x02, b"\x01")  # version 1
            + _der(0x04, self.private_bytes)
            + _der(0xA0, _OID_PRIME256V1)
            + _der(0xA1, _der(0x03, b"\x00" + self.public_bytes))
        )
        return _pem("EC PRIVATE KEY", _der(0x30, inner))

    def public_pem(self) -> str:
        """SubjectPublicKeyInfo ``PUBLIC KEY`` PEM."""
        algorithm = _der(0x30, _OID_EC_PUBLIC_KEY + _OID_PRIME256V1)
        subject = _der(0x03, b"\x00" + self.public_bytes)
        return _pem("PUBLIC KEY", _der(0x30, algorithm + subject))

    def sign(self, message: bytes) -> bytes:
        """ECDSA/SHA-256 signature in JOSE raw form (r || s, 64 bytes), low-s."""
        digest = hashlib.sha256(message).digest()
        z = int.from_bytes(digest, "big")
        private = int.from_bytes(self.private_bytes, "big")
        while True:
            k = secrets.randbelow(_N - 1) + 1
            point = _scalar_mult(k)
            assert point is not None
            r = point[0] % _N
            if r == 0:
                continue
            s = (pow(k, -1, _N) * (z + r * private)) % _N
            if s == 0:
                continue
            if s > _N // 2:
                s = _N - s
            return r.to_bytes(32, "big") + s.to_bytes(32, "big")


def verify_signature(public_key: str | bytes, message: bytes, signature: bytes) -> bool:
    """Verify a JOSE raw ECDSA/SHA-256 signature against a public key."""
    try:
        point = parse_public_key(public_key)
    except ValueError:
        return False
    if len(signature) != 64:
        return False
    r = int.from_bytes(signature[:32], "big")
    s = int.from_bytes(signature[32:], "big")
    if not (1 <= r < _N and 1 <= s < _N):
        return False
    z = int.from_bytes(hashlib.sha256(message).digest(), "big")
    w = pow(s, -1, _N)
    result = _point_add(_scalar_mult(z * w % _N), _scalar_mult(r * w % _N, point))
    return result is not None and result[0] % _N == r


def generate_vapid_keys() -> VapidKeyPair:
    return VapidKeyPair.generate()


def vapid_jwt(
    endpoint: str,
    subject: str,
    key_pair: VapidKeyPair,
    *,
    expires_in: int = 12 * 3600,
    now: int | None = None,
) -> str:
    """Signed ES256 VAPID JWT for a push endpoint (aud = endpoint origin)."""
    parts = urlsplit(endpoint)
    if parts.scheme not in ("https", "http") or not parts.netloc:
        raise ValueError(f"endpoint must be an absolute http(s) URL, got {endpoint!r}")
    if not (subject.startswith("mailto:") or subject.startswith("https://")):
        raise ValueError("VAPID subject must be a mailto: or https: URL")
    if not 0 < expires_in <= 24 * 3600:
        raise ValueError("expires_in must be within (0, 24h] per RFC 8292")
    issued = int(time.time()) if now is None else int(now)
    header = {"typ": "JWT", "alg": "ES256"}
    claims = {
        "aud": f"{parts.scheme}://{parts.netloc}",
        "exp": issued + expires_in,
        "sub": subject,
    }
    signing_input = ".".join(
        b64url_encode(json.dumps(part, separators=(",", ":")).encode()) for part in (header, claims)
    )
    signature = key_pair.sign(signing_input.encode("ascii"))
    return f"{signing_input}.{b64url_encode(signature)}"


def vapid_authorization_header(
    endpoint: str, subject: str, key_pair: VapidKeyPair, **kwargs: Any
) -> str:
    """``Authorization`` header value: ``vapid t=<jwt>, k=<public key>``."""
    token = vapid_jwt(endpoint, subject, key_pair, **kwargs)
    return f"vapid t={token}, k={key_pair.public_key}"


@dataclass(frozen=True)
class PushSubscription:
    endpoint: str
    p256dh: str
    auth: str
    expiration_time: int | None = None

    def __post_init__(self) -> None:
        parts = urlsplit(self.endpoint or "")
        is_local = parts.hostname in ("localhost", "127.0.0.1", "::1")
        if parts.scheme != "https" and not (parts.scheme == "http" and is_local):
            raise ValueError("subscription endpoint must be https (http only for localhost)")
        if not parts.netloc:
            raise ValueError("subscription endpoint must be an absolute URL")
        parse_public_key(self.p256dh)  # raises unless a valid P-256 point
        if len(b64url_decode(self.auth)) < 16:
            raise ValueError("subscription auth secret must decode to at least 16 bytes")

    @property
    def auth_bytes(self) -> bytes:
        return b64url_decode(self.auth)

    @property
    def p256dh_bytes(self) -> bytes:
        return b64url_decode(self.p256dh)

    def to_dict(self) -> dict[str, Any]:
        return {
            "endpoint": self.endpoint,
            "expirationTime": self.expiration_time,
            "keys": {"p256dh": self.p256dh, "auth": self.auth},
        }


def parse_subscription(data: str | dict[str, Any]) -> PushSubscription:
    """Parse the JSON a browser's ``PushSubscription.toJSON()`` produces."""
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except json.JSONDecodeError as exc:
            raise ValueError(f"subscription is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("subscription must be a JSON object")
    keys = data.get("keys")
    if not isinstance(keys, dict) or "p256dh" not in keys or "auth" not in keys:
        raise ValueError("subscription must contain keys.p256dh and keys.auth")
    if not data.get("endpoint"):
        raise ValueError("subscription must contain an endpoint")
    expiration = data.get("expirationTime")
    return PushSubscription(
        endpoint=str(data["endpoint"]),
        p256dh=str(keys["p256dh"]),
        auth=str(keys["auth"]),
        expiration_time=int(expiration) if expiration is not None else None,
    )


@dataclass
class PushMessage:
    title: str
    body: str = ""
    icon: str | None = None
    badge: str | None = None
    tag: str | None = None
    url: str = "/"
    data: dict[str, Any] = field(default_factory=dict)
    ttl: int = 86400
    urgency: str = "normal"

    def __post_init__(self) -> None:
        if not str(self.title).strip():
            raise ValueError("push message title is required")
        if self.urgency not in ("very-low", "low", "normal", "high"):
            raise ValueError(f"urgency must be very-low/low/normal/high, got {self.urgency!r}")
        if self.ttl < 0:
            raise ValueError("ttl must be >= 0")
        if len(self.payload_bytes()) > MAX_PAYLOAD_BYTES:
            raise ValueError(f"push payload exceeds {MAX_PAYLOAD_BYTES} bytes")

    def payload_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"title": self.title, "body": self.body, "url": self.url}
        if self.icon:
            payload["icon"] = self.icon
        if self.badge:
            payload["badge"] = self.badge
        if self.tag:
            payload["tag"] = self.tag
        if self.data:
            payload["data"] = self.data
        return payload

    def payload_bytes(self) -> bytes:
        return json.dumps(self.payload_dict(), separators=(",", ":"), ensure_ascii=False).encode()


@dataclass(frozen=True)
class PushResult:
    endpoint: str
    status: int
    detail: str = ""

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    @property
    def expired(self) -> bool:
        """404/410: the subscription is gone and should be deleted."""
        return self.status in (404, 410)


class PushSender(Protocol):
    """Transport interface: deliver ``message`` to ``subscription``."""

    def send(
        self, subscription: PushSubscription, message: PushMessage
    ) -> PushResult: ...  # pragma: no cover - protocol


def build_push_request(
    subscription: PushSubscription,
    message: PushMessage,
    *,
    subject: str,
    key_pair: VapidKeyPair,
    now: int | None = None,
) -> dict[str, Any]:
    """Describe the HTTP request a real sender must make.

    The JSON payload still needs RFC 8291 ``aes128gcm`` encryption against
    the subscription keys before it can be POSTed as-is; headers (VAPID
    authorization, TTL, urgency) are final.
    """
    return {
        "method": "POST",
        "url": subscription.endpoint,
        "headers": {
            "Authorization": vapid_authorization_header(
                subscription.endpoint, subject, key_pair, now=now
            ),
            "TTL": str(message.ttl),
            "Urgency": message.urgency,
            "Content-Type": "application/octet-stream",
            "Content-Encoding": "aes128gcm",
        },
        "payload": message.payload_bytes(),
        "payload_encrypted": False,
    }


class MockPushSender:
    """In-memory sender for tests/dev: records messages, never touches network."""

    def __init__(self, default_status: int = 201) -> None:
        self.default_status = default_status
        self.sent: list[tuple[PushSubscription, PushMessage]] = []
        self._status_by_endpoint: dict[str, int] = {}

    def fail_with(self, endpoint: str, status: int) -> None:
        self._status_by_endpoint[endpoint] = status

    def send(self, subscription: PushSubscription, message: PushMessage) -> PushResult:
        self.sent.append((subscription, message))
        status = self._status_by_endpoint.get(subscription.endpoint, self.default_status)
        return PushResult(endpoint=subscription.endpoint, status=status, detail="mock")

    def send_many(
        self, subscriptions: list[PushSubscription], message: PushMessage
    ) -> list[PushResult]:
        return [self.send(subscription, message) for subscription in subscriptions]


def subscription_fingerprint(subscription: PushSubscription) -> str:
    """Stable short id for de-duplicating stored subscriptions (not a secret)."""
    digest = hmac.new(b"spanstack-pwa", subscription.endpoint.encode(), hashlib.sha256).hexdigest()
    return digest[:16]
