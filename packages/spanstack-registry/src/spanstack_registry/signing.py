# Artifact integrity: SHA-256 checksum + HMAC-SHA256 signature (stdlib).
#
# The signature is ``hmac-sha256:<hex>`` over
# ``name@version\n<sha256-hex>`` with a shared secret key.  HMAC proves
# the artifact came from a holder of the key and was not altered; it is
# NOT public-key signing (any verifier holding the key can also sign),
# so treat the key as a registry/publisher secret.  A hosted public
# registry should move to asymmetric signatures (PLANNED; see
# docs/plugins-registry.md).  Verification always uses
# ``hmac.compare_digest``.
from __future__ import annotations

import hashlib
import hmac

__all__ = ["checksum", "sign", "verify", "verify_checksum"]


def checksum(data: bytes) -> str:
    """SHA-256 hex digest of the artifact bytes."""
    return hashlib.sha256(data).hexdigest()


def _key_bytes(key: str | bytes) -> bytes:
    return key.encode("utf-8") if isinstance(key, str) else bytes(key)


def sign(name: str, version: str, data: bytes, key: str | bytes) -> str:
    message = f"{name}@{version}\n{checksum(data)}".encode()
    digest = hmac.new(_key_bytes(key), message, hashlib.sha256).hexdigest()
    return f"hmac-sha256:{digest}"


def verify(
    name: str, version: str, data: bytes, signature: str | None, key: str | bytes | None
) -> bool:
    """True only when a key is configured and the signature matches."""
    if not signature or not key:
        return False
    return hmac.compare_digest(sign(name, version, data, key), signature)


def verify_checksum(data: bytes, expected: str | None) -> bool:
    if not expected:
        return False
    return hmac.compare_digest(checksum(data), expected.strip().lower())
