"""WebAuthn relying-party helpers (documented SUBSET; see package README).

Implemented: registration/authentication options, single-use expiring
challenges, clientDataJSON validation, authenticatorData parsing,
COSE_Key parsing for ES256 (-7) and RS256 (-257), attestation formats
``none`` and packed *self*-attestation, assertion signature verification,
credential stores (in-memory and SQLite) and signature-counter clone
detection.

Not implemented: packed x5c / fido-u2f / tpm / android-key / android-
safetynet / apple attestation, attestation certificate chain or MDS
validation, extension processing, EdDSA/ES384 etc. Those raise
:class:`UnsupportedAttestationError` / :class:`UnsupportedAlgorithmError`
rather than being silently accepted.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

from spanstack_passkeys import cbor
from spanstack_passkeys.crypto import (
    CryptoError,
    der_decode_ecdsa_signature,
    ecdsa_p256_verify,
    p256_point_on_curve,
    rsa_pkcs1v15_sha256_verify,
)

ALG_ES256 = -7
ALG_RS256 = -257
SUPPORTED_ALGORITHMS = (ALG_ES256, ALG_RS256)


class PasskeyError(Exception):
    """Base class for passkey / WebAuthn errors."""


class ValidationError(PasskeyError):
    """A ceremony response failed validation."""


class ChallengeError(ValidationError):
    """Challenge unknown, expired, already used, or for another purpose."""


class SignatureError(ValidationError):
    """Signature verification failed."""


class CloneDetectedError(ValidationError):
    """Signature counter did not increase: possible cloned authenticator."""


class UnsupportedAttestationError(ValidationError):
    """Attestation format outside the supported subset."""


class UnsupportedAlgorithmError(ValidationError):
    """COSE algorithm outside the supported subset (ES256/RS256)."""


class CredentialNotFoundError(PasskeyError):
    """No stored credential with the given id."""


# --- base64url helpers -------------------------------------------------------

_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]*$")


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(value: str) -> bytes:
    if not isinstance(value, str) or not _B64URL_RE.match(value):
        raise ValidationError(f"invalid base64url value: {value!r}")
    padded = value + "=" * (-len(value) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii"))
    except (binascii.Error, ValueError) as exc:
        raise ValidationError(f"invalid base64url value: {value!r}") from exc


# --- challenge store ---------------------------------------------------------


class ChallengeStore:
    """Single-use, expiring challenges, scoped by ceremony purpose."""

    def __init__(
        self,
        ttl_seconds: float = 300.0,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        self.ttl_seconds = ttl_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._pending: dict[bytes, tuple[str, float]] = {}

    def issue(self, purpose: str) -> bytes:
        """Create a fresh 32-byte challenge for ``purpose``."""
        challenge = secrets.token_bytes(32)
        with self._lock:
            self._purge()
            self._pending[challenge] = (purpose, self._clock() + self.ttl_seconds)
        return challenge

    def consume(self, challenge: bytes, purpose: str) -> None:
        """Validate and burn a challenge. Raises ChallengeError on any problem."""
        with self._lock:
            self._purge()
            entry = self._pending.get(challenge)
            if entry is not None and entry[0] == purpose:
                del self._pending[challenge]
        if entry is None:
            raise ChallengeError("challenge is unknown, expired, or already used")
        if entry[0] != purpose:
            raise ChallengeError(f"challenge was issued for {entry[0]!r}, not {purpose!r}")

    def _purge(self) -> None:
        now = self._clock()
        expired = [c for (c, (_, exp)) in self._pending.items() if exp <= now]
        for challenge in expired:
            del self._pending[challenge]

    def __len__(self) -> int:
        with self._lock:
            self._purge()
            return len(self._pending)


# --- parsed structures -------------------------------------------------------


@dataclass(frozen=True)
class ClientData:
    type: str
    challenge: bytes
    origin: str
    cross_origin: bool
    raw: bytes


def parse_client_data(raw: bytes) -> ClientData:
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValidationError("clientDataJSON is not valid UTF-8 JSON") from exc
    if not isinstance(parsed, dict):
        raise ValidationError("clientDataJSON must be a JSON object")
    for key in ("type", "challenge", "origin"):
        if not isinstance(parsed.get(key), str):
            raise ValidationError(f"clientDataJSON missing string field {key!r}")
    return ClientData(
        type=parsed["type"],
        challenge=b64url_decode(parsed["challenge"]),
        origin=parsed["origin"],
        cross_origin=bool(parsed.get("crossOrigin", False)),
        raw=raw,
    )


def validate_client_data(
    raw: bytes,
    *,
    expected_type: str,
    expected_challenge: bytes,
    allowed_origins: set[str] | frozenset[str],
) -> ClientData:
    """Parse and validate type / challenge / origin of clientDataJSON."""
    client_data = parse_client_data(raw)
    if client_data.type != expected_type:
        raise ValidationError(f"clientData type {client_data.type!r} != expected {expected_type!r}")
    if not secrets.compare_digest(client_data.challenge, expected_challenge):
        raise ChallengeError("clientData challenge does not match the issued challenge")
    if client_data.origin not in allowed_origins:
        raise ValidationError(f"origin {client_data.origin!r} is not allowed")
    if client_data.cross_origin:
        raise ValidationError("cross-origin ceremonies are not supported")
    return client_data


@dataclass(frozen=True)
class CoseKey:
    """A parsed COSE_Key: EC2/P-256 (ES256) or RSA (RS256)."""

    algorithm: int
    x: int | None = None  # EC2 x coordinate
    y: int | None = None  # EC2 y coordinate
    modulus: int | None = None  # RSA n
    exponent: int | None = None  # RSA e
    raw: bytes = b""

    def verify(self, message: bytes, signature: bytes) -> bool:
        if self.algorithm == ALG_ES256:
            assert self.x is not None and self.y is not None
            try:
                (r, s) = der_decode_ecdsa_signature(signature)
            except CryptoError:
                return False
            return ecdsa_p256_verify((self.x, self.y), message, r, s)
        if self.algorithm == ALG_RS256:
            assert self.modulus is not None and self.exponent is not None
            return rsa_pkcs1v15_sha256_verify(self.modulus, self.exponent, message, signature)
        raise UnsupportedAlgorithmError(f"unsupported COSE algorithm {self.algorithm}")

    def to_cbor_map(self) -> dict[int, Any]:
        if self.algorithm == ALG_ES256:
            assert self.x is not None and self.y is not None
            return {
                1: 2,
                3: ALG_ES256,
                -1: 1,
                -2: self.x.to_bytes(32, "big"),
                -3: self.y.to_bytes(32, "big"),
            }
        assert self.modulus is not None and self.exponent is not None
        size = (self.modulus.bit_length() + 7) // 8
        exp_size = max(1, (self.exponent.bit_length() + 7) // 8)
        return {
            1: 3,
            3: ALG_RS256,
            -1: self.modulus.to_bytes(size, "big"),
            -2: self.exponent.to_bytes(exp_size, "big"),
        }


def parse_cose_key(data: bytes) -> CoseKey:
    """Parse a COSE_Key from CBOR bytes (exactly one value)."""
    try:
        parsed = cbor.loads(data)
    except cbor.CborError as exc:
        raise ValidationError(f"invalid COSE_Key CBOR: {exc}") from exc
    return cose_key_from_map(parsed, raw=data)


def cose_key_from_map(parsed: Any, *, raw: bytes = b"", min_rsa_bits: int = 1024) -> CoseKey:
    if not isinstance(parsed, dict):
        raise ValidationError("COSE_Key must be a CBOR map")
    kty = parsed.get(1)
    algorithm = parsed.get(3)
    if algorithm not in SUPPORTED_ALGORITHMS:
        raise UnsupportedAlgorithmError(
            f"unsupported COSE algorithm {algorithm!r}; supported: ES256 (-7), RS256 (-257)"
        )
    if algorithm == ALG_ES256:
        if kty != 2:
            raise ValidationError("ES256 COSE_Key must have kty 2 (EC2)")
        if parsed.get(-1) != 1:
            raise UnsupportedAlgorithmError("only P-256 (crv 1) EC2 keys are supported")
        x_bytes, y_bytes = parsed.get(-2), parsed.get(-3)
        if not (isinstance(x_bytes, bytes) and len(x_bytes) == 32):
            raise ValidationError("EC2 x coordinate must be 32 bytes")
        if not (isinstance(y_bytes, bytes) and len(y_bytes) == 32):
            raise ValidationError("EC2 y coordinate must be 32 bytes")
        x = int.from_bytes(x_bytes, "big")
        y = int.from_bytes(y_bytes, "big")
        if not p256_point_on_curve(x, y):
            raise ValidationError("EC2 public point is not on the P-256 curve")
        return CoseKey(algorithm=algorithm, x=x, y=y, raw=raw)
    # RS256
    if kty != 3:
        raise ValidationError("RS256 COSE_Key must have kty 3 (RSA)")
    n_bytes, e_bytes = parsed.get(-1), parsed.get(-2)
    if not (isinstance(n_bytes, bytes) and n_bytes):
        raise ValidationError("RSA modulus must be non-empty bytes")
    if not (isinstance(e_bytes, bytes) and e_bytes):
        raise ValidationError("RSA exponent must be non-empty bytes")
    modulus = int.from_bytes(n_bytes, "big")
    exponent = int.from_bytes(e_bytes, "big")
    if modulus.bit_length() < min_rsa_bits:
        raise ValidationError(
            f"RSA modulus is {modulus.bit_length()} bits; minimum is {min_rsa_bits}"
        )
    if exponent < 3 or exponent % 2 == 0:
        raise ValidationError("RSA exponent must be odd and >= 3")
    return CoseKey(algorithm=algorithm, modulus=modulus, exponent=exponent, raw=raw)


@dataclass(frozen=True)
class AuthenticatorData:
    rp_id_hash: bytes
    flags: int
    sign_count: int
    aaguid: bytes | None = None
    credential_id: bytes | None = None
    credential_public_key: CoseKey | None = None
    extensions: dict[Any, Any] | None = None
    raw: bytes = b""

    @property
    def user_present(self) -> bool:
        return bool(self.flags & 0x01)

    @property
    def user_verified(self) -> bool:
        return bool(self.flags & 0x04)

    @property
    def backup_eligible(self) -> bool:
        return bool(self.flags & 0x08)

    @property
    def backed_up(self) -> bool:
        return bool(self.flags & 0x10)

    @property
    def has_attested_credential_data(self) -> bool:
        return bool(self.flags & 0x40)

    @property
    def has_extensions(self) -> bool:
        return bool(self.flags & 0x80)


def parse_authenticator_data(raw: bytes, *, min_rsa_bits: int = 1024) -> AuthenticatorData:
    if len(raw) < 37:
        raise ValidationError("authenticatorData is shorter than 37 bytes")
    rp_id_hash = raw[:32]
    flags = raw[32]
    sign_count = int.from_bytes(raw[33:37], "big")
    pos = 37
    aaguid = credential_id = None
    public_key = None
    if flags & 0x40:  # AT: attested credential data present
        if len(raw) < pos + 18:
            raise ValidationError("attested credential data is truncated")
        aaguid = raw[pos : pos + 16]
        cred_id_len = int.from_bytes(raw[pos + 16 : pos + 18], "big")
        pos += 18
        if cred_id_len == 0 or len(raw) < pos + cred_id_len:
            raise ValidationError("credential id in attested data is truncated")
        credential_id = raw[pos : pos + cred_id_len]
        pos += cred_id_len
        try:
            (key_map, consumed) = cbor.loads_partial(raw[pos:])
        except cbor.CborError as exc:
            raise ValidationError(f"invalid credential public key CBOR: {exc}") from exc
        public_key = cose_key_from_map(
            key_map, raw=raw[pos : pos + consumed], min_rsa_bits=min_rsa_bits
        )
        pos += consumed
    extensions = None
    if flags & 0x80:  # ED: extension outputs present (parsed, not validated)
        try:
            (extensions, consumed) = cbor.loads_partial(raw[pos:])
        except cbor.CborError as exc:
            raise ValidationError(f"invalid authenticator extensions CBOR: {exc}") from exc
        if not isinstance(extensions, dict):
            raise ValidationError("authenticator extensions must be a CBOR map")
        pos += consumed
    if pos != len(raw):
        raise ValidationError("trailing bytes in authenticatorData")
    return AuthenticatorData(
        rp_id_hash=rp_id_hash,
        flags=flags,
        sign_count=sign_count,
        aaguid=aaguid,
        credential_id=credential_id,
        credential_public_key=public_key,
        extensions=extensions,
        raw=raw,
    )


def _check_auth_data(
    auth_data: AuthenticatorData,
    *,
    rp_id: str,
    require_user_verification: bool,
) -> None:
    expected_hash = hashlib.sha256(rp_id.encode("utf-8")).digest()
    if not secrets.compare_digest(auth_data.rp_id_hash, expected_hash):
        raise ValidationError("authenticatorData rpIdHash does not match the RP id")
    if not auth_data.user_present:
        raise ValidationError("user-presence (UP) flag is not set")
    if require_user_verification and not auth_data.user_verified:
        raise ValidationError("user-verification (UV) flag is required but not set")


# --- credentials and stores --------------------------------------------------


@dataclass
class Credential:
    credential_id: bytes
    public_key: CoseKey
    sign_count: int = 0
    user_handle: bytes | None = None
    transports: tuple[str, ...] = ()
    aaguid: bytes | None = None
    attestation_format: str = "none"
    backup_eligible: bool = False
    backed_up: bool = False
    created_at: float = field(default_factory=time.time)

    @property
    def credential_id_b64(self) -> str:
        return b64url_encode(self.credential_id)


class InMemoryCredentialStore:
    """Dict-backed credential store (per-process)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_id: dict[bytes, tuple[str, Credential]] = {}

    def save(self, user_id: str, credential: Credential) -> None:
        with self._lock:
            self._by_id[credential.credential_id] = (user_id, credential)

    def get(self, credential_id: bytes) -> Credential:
        with self._lock:
            entry = self._by_id.get(credential_id)
        if entry is None:
            raise CredentialNotFoundError("unknown credential id")
        return entry[1]

    def user_id_for(self, credential_id: bytes) -> str:
        with self._lock:
            entry = self._by_id.get(credential_id)
        if entry is None:
            raise CredentialNotFoundError("unknown credential id")
        return entry[0]

    def list_for_user(self, user_id: str) -> list[Credential]:
        with self._lock:
            return [cred for (owner, cred) in self._by_id.values() if owner == user_id]

    def update_sign_count(self, credential_id: bytes, sign_count: int) -> None:
        with self._lock:
            entry = self._by_id.get(credential_id)
            if entry is None:
                raise CredentialNotFoundError("unknown credential id")
            entry[1].sign_count = sign_count

    def delete(self, credential_id: bytes) -> bool:
        with self._lock:
            return self._by_id.pop(credential_id, None) is not None


class SqliteCredentialStore:
    """SQLite-backed credential store (path or ``:memory:``)."""

    def __init__(self, path: str = ":memory:") -> None:
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        with self._lock, self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS passkey_credentials (
                    credential_id BLOB PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    public_key_cose BLOB NOT NULL,
                    sign_count INTEGER NOT NULL,
                    user_handle BLOB,
                    transports TEXT NOT NULL,
                    aaguid BLOB,
                    attestation_format TEXT NOT NULL,
                    backup_eligible INTEGER NOT NULL,
                    backed_up INTEGER NOT NULL,
                    created_at REAL NOT NULL
                )
                """
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> SqliteCredentialStore:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def save(self, user_id: str, credential: Credential) -> None:
        cose = credential.public_key.raw or cbor.dumps(credential.public_key.to_cbor_map())
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO passkey_credentials VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    credential.credential_id,
                    user_id,
                    cose,
                    credential.sign_count,
                    credential.user_handle,
                    json.dumps(list(credential.transports)),
                    credential.aaguid,
                    credential.attestation_format,
                    int(credential.backup_eligible),
                    int(credential.backed_up),
                    credential.created_at,
                ),
            )

    def _row_to_credential(self, row: tuple[Any, ...]) -> Credential:
        return Credential(
            credential_id=row[0],
            public_key=parse_cose_key(row[2]),
            sign_count=row[3],
            user_handle=row[4],
            transports=tuple(json.loads(row[5])),
            aaguid=row[6],
            attestation_format=row[7],
            backup_eligible=bool(row[8]),
            backed_up=bool(row[9]),
            created_at=row[10],
        )

    _COLUMNS = (
        "credential_id, user_id, public_key_cose, sign_count, user_handle, "
        "transports, aaguid, attestation_format, backup_eligible, backed_up, created_at"
    )

    def get(self, credential_id: bytes) -> Credential:
        with self._lock:
            row = self._conn.execute(
                f"SELECT {self._COLUMNS} FROM passkey_credentials WHERE credential_id = ?",
                (credential_id,),
            ).fetchone()
        if row is None:
            raise CredentialNotFoundError("unknown credential id")
        return self._row_to_credential(row)

    def user_id_for(self, credential_id: bytes) -> str:
        with self._lock:
            row = self._conn.execute(
                "SELECT user_id FROM passkey_credentials WHERE credential_id = ?",
                (credential_id,),
            ).fetchone()
        if row is None:
            raise CredentialNotFoundError("unknown credential id")
        return str(row[0])

    def list_for_user(self, user_id: str) -> list[Credential]:
        with self._lock:
            rows = self._conn.execute(
                f"SELECT {self._COLUMNS} FROM passkey_credentials WHERE user_id = ?",
                (user_id,),
            ).fetchall()
        return [self._row_to_credential(row) for row in rows]

    def update_sign_count(self, credential_id: bytes, sign_count: int) -> None:
        with self._lock, self._conn:
            cursor = self._conn.execute(
                "UPDATE passkey_credentials SET sign_count = ? WHERE credential_id = ?",
                (sign_count, credential_id),
            )
            if cursor.rowcount == 0:
                raise CredentialNotFoundError("unknown credential id")

    def delete(self, credential_id: bytes) -> bool:
        with self._lock, self._conn:
            cursor = self._conn.execute(
                "DELETE FROM passkey_credentials WHERE credential_id = ?",
                (credential_id,),
            )
            return cursor.rowcount > 0


CredentialStore = InMemoryCredentialStore | SqliteCredentialStore


# --- attestation / assertion verification ------------------------------------


def verify_attestation(
    attestation_object: bytes,
    client_data_json: bytes,
    *,
    rp_id: str,
    expected_challenge: bytes,
    allowed_origins: set[str] | frozenset[str],
    require_user_verification: bool = False,
    min_rsa_bits: int = 1024,
) -> Credential:
    """Verify a registration response; returns the new Credential (not stored).

    Supports attestation formats ``none`` and packed self-attestation only.
    """
    validate_client_data(
        client_data_json,
        expected_type="webauthn.create",
        expected_challenge=expected_challenge,
        allowed_origins=allowed_origins,
    )
    try:
        parsed = cbor.loads(attestation_object)
    except cbor.CborError as exc:
        raise ValidationError(f"invalid attestationObject CBOR: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValidationError("attestationObject must be a CBOR map")
    fmt = parsed.get("fmt")
    att_stmt = parsed.get("attStmt")
    auth_data_raw = parsed.get("authData")
    if not isinstance(fmt, str) or not isinstance(att_stmt, dict):
        raise ValidationError("attestationObject needs string fmt and map attStmt")
    if not isinstance(auth_data_raw, bytes):
        raise ValidationError("attestationObject needs byte-string authData")
    auth_data = parse_authenticator_data(auth_data_raw, min_rsa_bits=min_rsa_bits)
    _check_auth_data(auth_data, rp_id=rp_id, require_user_verification=require_user_verification)
    if not auth_data.has_attested_credential_data:
        raise ValidationError("registration authData has no attested credential data")
    assert auth_data.credential_id is not None
    assert auth_data.credential_public_key is not None

    if fmt == "none":
        if att_stmt:
            raise ValidationError("attestation format 'none' requires an empty attStmt")
    elif fmt == "packed":
        if "x5c" in att_stmt:
            raise UnsupportedAttestationError(
                "packed attestation with x5c certificate chain is not supported "
                "(only packed self-attestation)"
            )
        algorithm = att_stmt.get("alg")
        signature = att_stmt.get("sig")
        if algorithm != auth_data.credential_public_key.algorithm:
            raise ValidationError("packed attStmt alg does not match credential key alg")
        if not isinstance(signature, bytes):
            raise ValidationError("packed attStmt needs byte-string sig")
        signed = auth_data_raw + hashlib.sha256(client_data_json).digest()
        if not auth_data.credential_public_key.verify(signed, signature):
            raise SignatureError("packed self-attestation signature is invalid")
    else:
        raise UnsupportedAttestationError(
            f"attestation format {fmt!r} is not supported (only 'none' and packed self)"
        )

    return Credential(
        credential_id=auth_data.credential_id,
        public_key=auth_data.credential_public_key,
        sign_count=auth_data.sign_count,
        aaguid=auth_data.aaguid,
        attestation_format=fmt,
        backup_eligible=auth_data.backup_eligible,
        backed_up=auth_data.backed_up,
    )


def verify_assertion(
    credential: Credential,
    authenticator_data: bytes,
    client_data_json: bytes,
    signature: bytes,
    *,
    rp_id: str,
    expected_challenge: bytes,
    allowed_origins: set[str] | frozenset[str],
    require_user_verification: bool = False,
) -> AuthenticatorData:
    """Verify an authentication assertion against a stored credential.

    Checks clientData, rpIdHash, UP/UV flags, signature, and the signature
    counter (clone detection). Does not persist the new counter; callers
    (or :class:`RelyingParty`) update the store. Returns parsed authData.
    """
    validate_client_data(
        client_data_json,
        expected_type="webauthn.get",
        expected_challenge=expected_challenge,
        allowed_origins=allowed_origins,
    )
    auth_data = parse_authenticator_data(authenticator_data)
    _check_auth_data(auth_data, rp_id=rp_id, require_user_verification=require_user_verification)
    if auth_data.has_attested_credential_data:
        raise ValidationError("assertion authData must not contain attested credential data")
    signed = authenticator_data + hashlib.sha256(client_data_json).digest()
    if not credential.public_key.verify(signed, signature):
        raise SignatureError("assertion signature is invalid")
    if (credential.sign_count > 0 or auth_data.sign_count > 0) and (
        auth_data.sign_count <= credential.sign_count
    ):
        raise CloneDetectedError(
            f"signature counter did not increase "
            f"(stored {credential.sign_count}, received {auth_data.sign_count}); "
            "possible cloned authenticator"
        )
    return auth_data


# --- relying party facade ----------------------------------------------------


class RelyingParty:
    """Ties options generation, challenges, verification and storage together.

    ``origins`` is the exact allow-list of WebAuthn origins, e.g.
    ``{"https://example.com"}``. ``min_rsa_bits`` defaults to 1024 so test
    authenticators work; production deployments should pass 2048.
    """

    def __init__(
        self,
        rp_id: str,
        rp_name: str,
        origins: set[str] | frozenset[str],
        *,
        store: CredentialStore | None = None,
        challenge_store: ChallengeStore | None = None,
        timeout_ms: int = 60000,
        min_rsa_bits: int = 1024,
    ) -> None:
        if not rp_id or "://" in rp_id or "/" in rp_id:
            raise ValueError("rp_id must be a bare domain, e.g. 'example.com'")
        if not origins:
            raise ValueError("at least one allowed origin is required")
        self.rp_id = rp_id
        self.rp_name = rp_name
        self.origins = frozenset(origins)
        self.store: CredentialStore = store if store is not None else InMemoryCredentialStore()
        self.challenges = challenge_store if challenge_store is not None else ChallengeStore()
        self.timeout_ms = timeout_ms
        self.min_rsa_bits = min_rsa_bits

    # -- registration --
    def begin_registration(
        self,
        user_id: str,
        user_name: str,
        *,
        display_name: str | None = None,
        user_handle: bytes | None = None,
        attestation: str = "none",
        user_verification: str = "preferred",
        resident_key: str = "preferred",
        algorithms: tuple[int, ...] = SUPPORTED_ALGORITHMS,
    ) -> dict[str, Any]:
        """PublicKeyCredentialCreationOptions as a JSON-ready dict."""
        challenge = self.challenges.issue("registration")
        handle = user_handle if user_handle is not None else user_id.encode("utf-8")
        if len(handle) > 64:
            raise ValueError("user handle must be at most 64 bytes")
        return {
            "challenge": b64url_encode(challenge),
            "rp": {"id": self.rp_id, "name": self.rp_name},
            "user": {
                "id": b64url_encode(handle),
                "name": user_name,
                "displayName": display_name or user_name,
            },
            "pubKeyCredParams": [{"type": "public-key", "alg": alg} for alg in algorithms],
            "timeout": self.timeout_ms,
            "attestation": attestation,
            "authenticatorSelection": {
                "residentKey": resident_key,
                "userVerification": user_verification,
            },
            "excludeCredentials": [
                self._descriptor(cred) for cred in self.store.list_for_user(user_id)
            ],
        }

    def finish_registration(
        self,
        user_id: str,
        response: dict[str, Any],
        *,
        require_user_verification: bool = False,
        user_handle: bytes | None = None,
    ) -> Credential:
        """Verify a registration response dict and store the credential.

        The challenge embedded in clientDataJSON is consumed (single-use)
        before verification, so a failed attempt cannot be replayed.
        """
        inner = self._response_inner(response)
        client_data_raw = b64url_decode(self._require_str(inner, "clientDataJSON"))
        challenge = parse_client_data(client_data_raw).challenge
        self.challenges.consume(challenge, "registration")
        credential = verify_attestation(
            b64url_decode(self._require_str(inner, "attestationObject")),
            client_data_raw,
            rp_id=self.rp_id,
            expected_challenge=challenge,
            allowed_origins=self.origins,
            require_user_verification=require_user_verification,
            min_rsa_bits=self.min_rsa_bits,
        )
        response_id = response.get("rawId") or response.get("id")
        if isinstance(response_id, str) and b64url_decode(response_id) != (
            credential.credential_id
        ):
            raise ValidationError("response id does not match attested credential id")
        transports = inner.get("transports") or response.get("transports") or []
        credential = replace(
            credential,
            user_handle=user_handle,
            transports=tuple(str(t) for t in transports),
        )
        self.store.save(user_id, credential)
        return credential

    # -- authentication --
    def begin_authentication(
        self,
        user_id: str | None = None,
        *,
        user_verification: str = "preferred",
    ) -> dict[str, Any]:
        """PublicKeyCredentialRequestOptions as a JSON-ready dict.

        With ``user_id=None`` this is a discoverable-credential (usernameless)
        flow with an empty allowCredentials list.
        """
        challenge = self.challenges.issue("authentication")
        allow = (
            [self._descriptor(cred) for cred in self.store.list_for_user(user_id)]
            if user_id is not None
            else []
        )
        return {
            "challenge": b64url_encode(challenge),
            "rpId": self.rp_id,
            "timeout": self.timeout_ms,
            "userVerification": user_verification,
            "allowCredentials": allow,
        }

    def finish_authentication(
        self,
        response: dict[str, Any],
        *,
        require_user_verification: bool = False,
    ) -> tuple[str, Credential]:
        """Verify an assertion response dict; returns (user_id, credential).

        Updates the stored signature counter on success.
        """
        inner = self._response_inner(response)
        raw_id = response.get("rawId") or response.get("id")
        if not isinstance(raw_id, str):
            raise ValidationError("authentication response needs an id/rawId")
        credential_id = b64url_decode(raw_id)
        credential = self.store.get(credential_id)
        user_id = self.store.user_id_for(credential_id)
        client_data_raw = b64url_decode(self._require_str(inner, "clientDataJSON"))
        challenge = parse_client_data(client_data_raw).challenge
        self.challenges.consume(challenge, "authentication")
        auth_data = verify_assertion(
            credential,
            b64url_decode(self._require_str(inner, "authenticatorData")),
            client_data_raw,
            b64url_decode(self._require_str(inner, "signature")),
            rp_id=self.rp_id,
            expected_challenge=challenge,
            allowed_origins=self.origins,
            require_user_verification=require_user_verification,
        )
        user_handle = inner.get("userHandle")
        if (
            isinstance(user_handle, str)
            and user_handle
            and credential.user_handle is not None
            and b64url_decode(user_handle) != credential.user_handle
        ):
            raise ValidationError("assertion userHandle does not match the credential")
        self.store.update_sign_count(credential_id, auth_data.sign_count)
        credential.sign_count = auth_data.sign_count
        return user_id, credential

    # -- helpers --
    @staticmethod
    def _descriptor(credential: Credential) -> dict[str, Any]:
        descriptor: dict[str, Any] = {
            "type": "public-key",
            "id": credential.credential_id_b64,
        }
        if credential.transports:
            descriptor["transports"] = list(credential.transports)
        return descriptor

    @staticmethod
    def _response_inner(response: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(response, dict):
            raise ValidationError("response must be a dict")
        if response.get("type", "public-key") != "public-key":
            raise ValidationError("response type must be 'public-key'")
        inner = response.get("response")
        if not isinstance(inner, dict):
            raise ValidationError("response.response must be a dict")
        return inner

    @staticmethod
    def _require_str(mapping: dict[str, Any], key: str) -> str:
        value = mapping.get(key)
        if not isinstance(value, str):
            raise ValidationError(f"response is missing string field {key!r}")
        return value
