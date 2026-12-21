"""Pure-Python signature primitives for ES256 and RS256 (stdlib only).

ECDSA over NIST P-256 is implemented with plain integer arithmetic.
It is NOT constant-time: verification (public data) is the intended
relying-party use. Signing exists for the synthetic test authenticator
and uses RFC 6979 deterministic nonces; do not use it to protect real
private keys in production.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

# NIST P-256 domain parameters.
_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
_A = _P - 3
_B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
_G = (
    0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
    0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5,
)
_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551

Point = tuple[int, int] | None  # None is the point at infinity

_SHA256_DIGEST_INFO_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")


class CryptoError(ValueError):
    """Invalid key or signature material."""


def _point_add(p1: Point, p2: Point) -> Point:
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    (x1, y1), (x2, y2) = p1, p2
    if x1 == x2 and (y1 + y2) % _P == 0:
        return None
    if p1 == p2:
        slope = (3 * x1 * x1 + _A) * pow(2 * y1, -1, _P) % _P
    else:
        slope = (y2 - y1) * pow(x2 - x1, -1, _P) % _P
    x3 = (slope * slope - x1 - x2) % _P
    y3 = (slope * (x1 - x3) - y1) % _P
    return (x3, y3)


def _scalar_mul(k: int, point: Point) -> Point:
    result: Point = None
    addend = point
    while k:
        if k & 1:
            result = _point_add(result, addend)
        addend = _point_add(addend, addend)
        k >>= 1
    return result


def p256_public_key(private_key: int) -> tuple[int, int]:
    """Public point ``(x, y)`` for a P-256 private scalar."""
    if not 1 <= private_key < _N:
        raise CryptoError("P-256 private key out of range")
    point = _scalar_mul(private_key, _G)
    assert point is not None
    return point


def p256_generate_keypair() -> tuple[int, tuple[int, int]]:
    """Generate a fresh P-256 keypair ``(private_scalar, (x, y))``."""
    private_key = secrets.randbelow(_N - 1) + 1
    return private_key, p256_public_key(private_key)


def p256_point_on_curve(x: int, y: int) -> bool:
    if not (0 <= x < _P and 0 <= y < _P):
        return False
    return (y * y - (x * x * x + _A * x + _B)) % _P == 0


def _hash_to_int(digest: bytes) -> int:
    value = int.from_bytes(digest, "big")
    excess = len(digest) * 8 - _N.bit_length()
    if excess > 0:
        value >>= excess
    return value


def ecdsa_p256_verify(public_key: tuple[int, int], message: bytes, r: int, s: int) -> bool:
    """Verify an ECDSA P-256 / SHA-256 signature given as integers r, s."""
    (x, y) = public_key
    if not p256_point_on_curve(x, y):
        return False
    if not (1 <= r < _N and 1 <= s < _N):
        return False
    e = _hash_to_int(hashlib.sha256(message).digest())
    w = pow(s, -1, _N)
    point = _point_add(_scalar_mul(e * w % _N, _G), _scalar_mul(r * w % _N, (x, y)))
    if point is None:
        return False
    return point[0] % _N == r


def _rfc6979_nonce(private_key: int, digest: bytes) -> int:
    # RFC 6979 section 3.2 with HMAC-SHA256; qlen = hlen = 256 bits.
    bx = private_key.to_bytes(32, "big")
    bh = (_hash_to_int(digest) % _N).to_bytes(32, "big")
    v = b"\x01" * 32
    k = b"\x00" * 32
    k = hmac.new(k, v + b"\x00" + bx + bh, hashlib.sha256).digest()
    v = hmac.new(k, v, hashlib.sha256).digest()
    k = hmac.new(k, v + b"\x01" + bx + bh, hashlib.sha256).digest()
    v = hmac.new(k, v, hashlib.sha256).digest()
    while True:
        v = hmac.new(k, v, hashlib.sha256).digest()
        candidate = int.from_bytes(v, "big")
        if 1 <= candidate < _N:
            return candidate
        k = hmac.new(k, v + b"\x00", hashlib.sha256).digest()
        v = hmac.new(k, v, hashlib.sha256).digest()


def ecdsa_p256_sign(private_key: int, message: bytes) -> tuple[int, int]:
    """Sign with ECDSA P-256 / SHA-256 (RFC 6979 nonce, low-s normalised).

    Test/synthetic-authenticator use only; not constant-time.
    """
    if not 1 <= private_key < _N:
        raise CryptoError("P-256 private key out of range")
    digest = hashlib.sha256(message).digest()
    e = _hash_to_int(digest)
    nonce = _rfc6979_nonce(private_key, digest)
    point = _scalar_mul(nonce, _G)
    assert point is not None
    r = point[0] % _N
    s = pow(nonce, -1, _N) * (e + r * private_key) % _N
    if r == 0 or s == 0:  # astronomically unlikely with RFC 6979
        raise CryptoError("degenerate ECDSA signature")
    if s > _N // 2:
        s = _N - s
    return r, s


def der_encode_ecdsa_signature(r: int, s: int) -> bytes:
    """Encode (r, s) as an ASN.1 DER ECDSA-Sig-Value (WebAuthn ES256 form)."""

    def integer(value: int) -> bytes:
        raw = value.to_bytes(max(1, (value.bit_length() + 7) // 8), "big")
        if raw[0] & 0x80:
            raw = b"\x00" + raw
        return b"\x02" + bytes([len(raw)]) + raw

    body = integer(r) + integer(s)
    return b"\x30" + bytes([len(body)]) + body


def der_decode_ecdsa_signature(data: bytes) -> tuple[int, int]:
    """Parse a DER ECDSA-Sig-Value strictly; raises CryptoError if malformed."""
    pos = 0

    def read_byte() -> int:
        nonlocal pos
        if pos >= len(data):
            raise CryptoError("truncated DER signature")
        value = data[pos]
        pos += 1
        return value

    def read_integer() -> int:
        if read_byte() != 0x02:
            raise CryptoError("DER signature: expected INTEGER")
        length = read_byte()
        if length == 0 or length & 0x80:
            raise CryptoError("DER signature: bad INTEGER length")
        raw = data[pos : pos + length]
        if len(raw) != length:
            raise CryptoError("truncated DER signature")
        pos_advance(length)
        if raw[0] & 0x80:
            raise CryptoError("DER signature: negative INTEGER")
        if length > 1 and raw[0] == 0 and not raw[1] & 0x80:
            raise CryptoError("DER signature: non-minimal INTEGER")
        return int.from_bytes(raw, "big")

    def pos_advance(count: int) -> None:
        nonlocal pos
        pos += count

    if read_byte() != 0x30:
        raise CryptoError("DER signature: expected SEQUENCE")
    total = read_byte()
    if total & 0x80 or total != len(data) - 2:
        raise CryptoError("DER signature: bad SEQUENCE length")
    r = read_integer()
    s = read_integer()
    if pos != len(data):
        raise CryptoError("DER signature: trailing bytes")
    return r, s


def rsa_pkcs1v15_sha256_verify(
    modulus: int, exponent: int, message: bytes, signature: bytes
) -> bool:
    """Verify an RSASSA-PKCS1-v1_5 / SHA-256 signature (RS256)."""
    if modulus <= 0 or exponent < 3 or exponent % 2 == 0:
        return False
    size = (modulus.bit_length() + 7) // 8
    if len(signature) != size:
        return False
    sig_int = int.from_bytes(signature, "big")
    if sig_int >= modulus:
        return False
    encoded = pow(sig_int, exponent, modulus).to_bytes(size, "big")
    digest = hashlib.sha256(message).digest()
    tail = _SHA256_DIGEST_INFO_PREFIX + digest
    if size < len(tail) + 11:
        return False
    expected = b"\x00\x01" + b"\xff" * (size - len(tail) - 3) + b"\x00" + tail
    return hmac.compare_digest(encoded, expected)


def rsa_pkcs1v15_sha256_sign(modulus: int, private_exponent: int, message: bytes) -> bytes:
    """Sign with RSASSA-PKCS1-v1_5 / SHA-256. Test/synthetic use only."""
    size = (modulus.bit_length() + 7) // 8
    digest = hashlib.sha256(message).digest()
    tail = _SHA256_DIGEST_INFO_PREFIX + digest
    if size < len(tail) + 11:
        raise CryptoError("RSA modulus too small for RS256")
    encoded = b"\x00\x01" + b"\xff" * (size - len(tail) - 3) + b"\x00" + tail
    return pow(int.from_bytes(encoded, "big"), private_exponent, modulus).to_bytes(size, "big")
