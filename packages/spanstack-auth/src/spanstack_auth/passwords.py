# Password hashing: hashlib.scrypt with per-password salt.
#
# Encoded formats (self-describing, parameters included):
#   scrypt$n$r$p$salt_b64$hash_b64
#   pbkdf2_sha256$iterations$salt_b64$hash_b64   (fallback only)
#
# scrypt is preferred. pbkdf2-sha256 is used only when the platform's
# OpenSSL build lacks scrypt (hashlib.scrypt raises), and existing
# pbkdf2 hashes still verify everywhere; needs_rehash() flags them so
# they can be upgraded on next login.
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
PBKDF2_ITERATIONS = 600_000
_SALT_BYTES = 16


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _scrypt(password: bytes, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password, salt=salt, n=n, r=r, p=p, dklen=SCRYPT_DKLEN)


def hash_password(password: str) -> str:
    """Hash ``password`` for storage. Never store the plain text."""
    if not isinstance(password, str) or not password:
        raise ValueError("password must be a non-empty string")
    salt = secrets.token_bytes(_SALT_BYTES)
    raw = password.encode("utf-8")
    try:
        digest = _scrypt(raw, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
    except (ValueError, MemoryError, AttributeError):
        digest = hashlib.pbkdf2_hmac("sha256", raw, salt, PBKDF2_ITERATIONS, dklen=SCRYPT_DKLEN)
        return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${_b64(salt)}${_b64(digest)}"
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, encoded: str | None) -> bool:
    """Constant-time verification against an encoded hash."""
    if not encoded or not isinstance(password, str):
        return False
    parts = encoded.split("$")
    raw = password.encode("utf-8")
    try:
        if parts[0] == "scrypt" and len(parts) == 6:
            _, n, r, p, salt_b64, hash_b64 = parts
            expected = _unb64(hash_b64)
            candidate = hashlib.scrypt(
                raw,
                salt=_unb64(salt_b64),
                n=int(n),
                r=int(r),
                p=int(p),
                dklen=len(expected),
            )
            return hmac.compare_digest(candidate, expected)
        if parts[0] == "pbkdf2_sha256" and len(parts) == 4:
            _, iterations, salt_b64, hash_b64 = parts
            expected = _unb64(hash_b64)
            candidate = hashlib.pbkdf2_hmac(
                "sha256", raw, _unb64(salt_b64), int(iterations), dklen=len(expected)
            )
            return hmac.compare_digest(candidate, expected)
    except (ValueError, MemoryError):
        return False
    return False


def needs_rehash(encoded: str | None) -> bool:
    """True when the hash uses weaker/older parameters than current."""
    if not encoded:
        return True
    parts = encoded.split("$")
    if parts[0] != "scrypt" or len(parts) != 6:
        return True
    try:
        n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
    except ValueError:
        return True
    return (n, r, p) != (SCRYPT_N, SCRYPT_R, SCRYPT_P)
