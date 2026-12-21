"""A synthetic (software) authenticator for tests and local development.

It produces real WebAuthn-shaped registration/assertion responses signed
with freshly generated ES256 or RS256 keys, so relying-party code can be
exercised end-to-end without hardware. NOT for production use: private
keys live in process memory and signing is not constant-time.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass
from typing import Any

from spanstack_passkeys import cbor
from spanstack_passkeys.core import ALG_ES256, ALG_RS256, b64url_encode
from spanstack_passkeys.crypto import (
    der_encode_ecdsa_signature,
    ecdsa_p256_sign,
    p256_generate_keypair,
    rsa_pkcs1v15_sha256_sign,
)

_SMALL_PRIMES = (
    3,
    5,
    7,
    11,
    13,
    17,
    19,
    23,
    29,
    31,
    37,
    41,
    43,
    47,
    53,
    59,
    61,
    67,
    71,
    73,
    79,
    83,
    89,
    97,
    101,
    103,
    107,
    109,
    113,
    127,
    131,
    137,
    139,
    149,
    151,
    157,
    163,
    167,
    173,
    179,
    181,
    191,
    193,
    197,
    199,
)


def _is_probable_prime(candidate: int, rounds: int = 16) -> bool:
    for prime in _SMALL_PRIMES:
        if candidate % prime == 0:
            return candidate == prime
    d = candidate - 1
    shifts = 0
    while d % 2 == 0:
        d //= 2
        shifts += 1
    for _ in range(rounds):
        base = secrets.randbelow(candidate - 3) + 2
        value = pow(base, d, candidate)
        if value in (1, candidate - 1):
            continue
        for _ in range(shifts - 1):
            value = value * value % candidate
            if value == candidate - 1:
                break
        else:
            return False
    return True


def _generate_prime(bits: int) -> int:
    while True:
        candidate = secrets.randbits(bits) | (1 << (bits - 1)) | 1
        if _is_probable_prime(candidate):
            return candidate


def rsa_generate_keypair(bits: int = 1024) -> tuple[int, int, int]:
    """Generate an RSA keypair ``(modulus, exponent, private_exponent)``.

    Test use only; pure-Python prime generation. ``bits`` must be even.
    """
    if bits < 512 or bits % 2:
        raise ValueError("bits must be even and >= 512")
    exponent = 65537
    while True:
        p = _generate_prime(bits // 2)
        q = _generate_prime(bits // 2)
        if p == q:
            continue
        modulus = p * q
        if modulus.bit_length() != bits:
            continue
        phi = (p - 1) * (q - 1)
        try:
            private_exponent = pow(exponent, -1, phi)
        except ValueError:
            continue
        return modulus, exponent, private_exponent


@dataclass
class _StoredKey:
    algorithm: int
    private_key: int  # EC scalar or RSA private exponent
    public_map: dict[int, Any]
    modulus: int | None
    sign_count: int
    user_handle: bytes | None


class SyntheticAuthenticator:
    """In-memory authenticator supporting ES256 and RS256 credentials."""

    def __init__(
        self,
        *,
        algorithm: int = ALG_ES256,
        rsa_bits: int = 1024,
        user_present: bool = True,
        user_verified: bool = True,
        aaguid: bytes = bytes(16),
    ) -> None:
        if algorithm not in (ALG_ES256, ALG_RS256):
            raise ValueError("algorithm must be -7 (ES256) or -257 (RS256)")
        if len(aaguid) != 16:
            raise ValueError("aaguid must be 16 bytes")
        self.algorithm = algorithm
        self.rsa_bits = rsa_bits
        self.user_present = user_present
        self.user_verified = user_verified
        self.aaguid = aaguid
        self._keys: dict[bytes, _StoredKey] = {}

    @property
    def credential_ids(self) -> list[bytes]:
        return list(self._keys)

    def _flags(self, *, attested: bool) -> int:
        flags = 0
        if self.user_present:
            flags |= 0x01
        if self.user_verified:
            flags |= 0x04
        if attested:
            flags |= 0x40
        return flags

    @staticmethod
    def _client_data(ceremony_type: str, challenge: bytes, origin: str) -> bytes:
        return json.dumps(
            {
                "type": ceremony_type,
                "challenge": b64url_encode(challenge),
                "origin": origin,
                "crossOrigin": False,
            },
            separators=(",", ":"),
        ).encode("utf-8")

    def _sign(self, key: _StoredKey, message: bytes) -> bytes:
        if key.algorithm == ALG_ES256:
            (r, s) = ecdsa_p256_sign(key.private_key, message)
            return der_encode_ecdsa_signature(r, s)
        assert key.modulus is not None
        return rsa_pkcs1v15_sha256_sign(key.modulus, key.private_key, message)

    def create_credential(
        self,
        *,
        challenge: bytes,
        rp_id: str,
        origin: str,
        user_handle: bytes | None = None,
        attestation_format: str = "none",
        sign_count: int = 0,
    ) -> dict[str, Any]:
        """Produce a registration response dict (WebAuthn JSON shape)."""
        if attestation_format not in ("none", "packed"):
            raise ValueError("attestation_format must be 'none' or 'packed'")
        credential_id = secrets.token_bytes(32)
        if self.algorithm == ALG_ES256:
            (private_key, (x, y)) = p256_generate_keypair()
            public_map: dict[int, Any] = {
                1: 2,
                3: ALG_ES256,
                -1: 1,
                -2: x.to_bytes(32, "big"),
                -3: y.to_bytes(32, "big"),
            }
            modulus = None
        else:
            (modulus, exponent, private_key) = rsa_generate_keypair(self.rsa_bits)
            public_map = {
                1: 3,
                3: ALG_RS256,
                -1: modulus.to_bytes(self.rsa_bits // 8, "big"),
                -2: exponent.to_bytes(3, "big"),
            }
        key = _StoredKey(
            algorithm=self.algorithm,
            private_key=private_key,
            public_map=public_map,
            modulus=modulus,
            sign_count=sign_count,
            user_handle=user_handle,
        )
        self._keys[credential_id] = key

        auth_data = (
            hashlib.sha256(rp_id.encode("utf-8")).digest()
            + bytes([self._flags(attested=True)])
            + sign_count.to_bytes(4, "big")
            + self.aaguid
            + len(credential_id).to_bytes(2, "big")
            + credential_id
            + cbor.dumps(public_map)
        )
        client_data = self._client_data("webauthn.create", challenge, origin)
        if attestation_format == "none":
            att_stmt: dict[str, Any] = {}
        else:
            signed = auth_data + hashlib.sha256(client_data).digest()
            att_stmt = {"alg": self.algorithm, "sig": self._sign(key, signed)}
        attestation_object = cbor.dumps(
            {"fmt": attestation_format, "attStmt": att_stmt, "authData": auth_data}
        )
        return {
            "id": b64url_encode(credential_id),
            "rawId": b64url_encode(credential_id),
            "type": "public-key",
            "authenticatorAttachment": "platform",
            "response": {
                "clientDataJSON": b64url_encode(client_data),
                "attestationObject": b64url_encode(attestation_object),
                "transports": ["internal"],
            },
            "clientExtensionResults": {},
        }

    def get_assertion(
        self,
        *,
        challenge: bytes,
        rp_id: str,
        origin: str,
        credential_id: bytes | None = None,
        user_handle: bytes | None = None,
    ) -> dict[str, Any]:
        """Produce an authentication response dict; increments the counter."""
        if credential_id is None:
            if len(self._keys) != 1:
                raise ValueError("credential_id is required unless exactly one exists")
            credential_id = next(iter(self._keys))
        key = self._keys[credential_id]
        key.sign_count += 1
        auth_data = (
            hashlib.sha256(rp_id.encode("utf-8")).digest()
            + bytes([self._flags(attested=False)])
            + key.sign_count.to_bytes(4, "big")
        )
        client_data = self._client_data("webauthn.get", challenge, origin)
        signed = auth_data + hashlib.sha256(client_data).digest()
        handle = user_handle if user_handle is not None else key.user_handle
        return {
            "id": b64url_encode(credential_id),
            "rawId": b64url_encode(credential_id),
            "type": "public-key",
            "authenticatorAttachment": "platform",
            "response": {
                "clientDataJSON": b64url_encode(client_data),
                "authenticatorData": b64url_encode(auth_data),
                "signature": b64url_encode(self._sign(key, signed)),
                "userHandle": b64url_encode(handle) if handle else None,
            },
            "clientExtensionResults": {},
        }
