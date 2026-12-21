# Enterprise security (Milestone 11): RBAC + ABAC, API keys, IP allowlists,
# ChaCha20 field encryption (encrypt-then-MAC, key rotation), secrets
# providers, password policy + lockout, CSP/security headers, signed
# webhooks, and data classification. Stdlib only.
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import sqlite3
import struct
import time
import uuid
from collections.abc import Callable, Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Any]
Send = Callable[[Message], Any]
ASGIApp = Callable[[Scope, Receive, Send], Any]

# --- permissions / RBAC ---------------------------------------------------------


def permission_matches(granted: str, required: str) -> bool:
    """Wildcard match: ``*`` matches all, ``users.*`` matches ``users.read``
    (any depth under the prefix), exact strings match themselves."""
    if granted == "*" or granted == required:
        return True
    if granted.endswith(".*"):
        prefix = granted[:-2]
        return required == prefix or required.startswith(prefix + ".")
    return False


@dataclass
class Role:
    name: str
    permissions: tuple[str, ...] = ()
    parents: tuple[str, ...] = ()  # roles this role inherits from


class RBACEngine:
    """Role hierarchy with tenant-scoped assignments.

    An assignment with ``tenant=None`` is global (applies in every tenant);
    a tenant-scoped assignment applies only in that tenant.
    """

    def __init__(self) -> None:
        self._roles: dict[str, Role] = {}
        self._assignments: dict[tuple[str, str | None], set[str]] = {}

    def add_role(
        self,
        name: str,
        permissions: Sequence[str] = (),
        parents: Sequence[str] = (),
    ) -> Role:
        role = Role(name=name, permissions=tuple(permissions), parents=tuple(parents))
        self._roles[name] = role
        return role

    def assign(self, user: str, role: str, *, tenant: str | None = None) -> None:
        if role not in self._roles:
            raise KeyError(f"unknown role: {role!r}")
        self._assignments.setdefault((user, tenant), set()).add(role)

    def revoke(self, user: str, role: str, *, tenant: str | None = None) -> bool:
        roles = self._assignments.get((user, tenant), set())
        if role in roles:
            roles.discard(role)
            return True
        return False

    def roles_for(self, user: str, *, tenant: str | None = None) -> set[str]:
        roles = set(self._assignments.get((user, None), set()))
        if tenant is not None:
            roles |= self._assignments.get((user, tenant), set())
        return roles

    def _permissions_of(self, role_name: str, seen: set[str]) -> set[str]:
        if role_name in seen:
            return set()
        seen.add(role_name)
        role = self._roles.get(role_name)
        if role is None:
            return set()
        permissions = set(role.permissions)
        for parent in role.parents:
            permissions |= self._permissions_of(parent, seen)
        return permissions

    def can(self, user: str, permission: str, *, tenant: str | None = None) -> bool:
        granted: set[str] = set()
        for role_name in self.roles_for(user, tenant=tenant):
            granted |= self._permissions_of(role_name, set())
        return any(permission_matches(g, permission) for g in granted)


# --- ABAC -----------------------------------------------------------------------


@dataclass
class Policy:
    """ABAC policy. ``conditions`` maps attribute paths to expected values
    or callables ``(subject, resource) -> bool``. Attribute paths look in
    subject first, then resource; ``subject.x``/``resource.x`` force a side.
    """

    name: str
    effect: str  # "allow" | "deny"
    action: str  # wildcard-matched like permissions
    resource: str = "*"  # matched against resource["type"] if present
    conditions: Mapping[str, Any] = field(default_factory=dict)


class PolicyEngine:
    """Deny-overrides ABAC: any matching deny wins; default is deny."""

    def __init__(self, policies: Sequence[Policy] = ()) -> None:
        self.policies: list[Policy] = list(policies)

    def add(self, policy: Policy) -> Policy:
        self.policies.append(policy)
        return policy

    @staticmethod
    def _condition_ok(
        key: str, expected: Any, subject: Mapping[str, Any], resource: Mapping[str, Any]
    ) -> bool:
        if callable(expected):
            return bool(expected(subject, resource))
        if key.startswith("subject."):
            actual = subject.get(key[len("subject.") :])
        elif key.startswith("resource."):
            actual = resource.get(key[len("resource.") :])
        elif key in subject:
            actual = subject.get(key)
        else:
            actual = resource.get(key)
        if isinstance(expected, (list, tuple, set)):
            return actual in expected
        return actual == expected

    def _matches(
        self,
        policy: Policy,
        subject: Mapping[str, Any],
        action: str,
        resource: Mapping[str, Any],
    ) -> bool:
        if not permission_matches(policy.action, action):
            return False
        resource_type = str(resource.get("type", "*"))
        if policy.resource != "*" and not permission_matches(policy.resource, resource_type):
            return False
        return all(
            self._condition_ok(k, v, subject, resource) for k, v in policy.conditions.items()
        )

    def explain(
        self, subject: Mapping[str, Any], action: str, resource: Mapping[str, Any]
    ) -> dict[str, Any]:
        matched = [p for p in self.policies if self._matches(p, subject, action, resource)]
        denies = [p.name for p in matched if p.effect == "deny"]
        allows = [p.name for p in matched if p.effect == "allow"]
        allowed = bool(allows) and not denies
        return {
            "allowed": allowed,
            "matched_allow": allows,
            "matched_deny": denies,
            "reason": ("deny-overrides" if denies else "allowed" if allows else "default deny"),
        }

    def evaluate(
        self, subject: Mapping[str, Any], action: str, resource: Mapping[str, Any]
    ) -> bool:
        return bool(self.explain(subject, action, resource)["allowed"])


# --- API keys ---------------------------------------------------------------------


class APIKeyError(Exception):
    """API key verification failure (unknown/revoked/expired/scope/IP)."""


class APIKeyManager:
    """Scoped API keys; only the sha256 hash of the secret is stored.

    Plaintext format: ``nxk_<prefix>_<secret>`` shown once at creation.
    """

    def __init__(self, path: str | Path = ":memory:") -> None:
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS api_keys ("
            " id TEXT PRIMARY KEY, name TEXT NOT NULL, prefix TEXT UNIQUE NOT NULL,"
            " secret_hash TEXT NOT NULL, scopes TEXT NOT NULL DEFAULT '[]',"
            " tenant TEXT, expires_at REAL, ip_allowlist TEXT NOT NULL DEFAULT '[]',"
            " revoked INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL,"
            " last_used_at REAL)"
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    @staticmethod
    def _record(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "prefix": row["prefix"],
            "scopes": json.loads(row["scopes"]),
            "tenant": row["tenant"],
            "expires_at": row["expires_at"],
            "ip_allowlist": json.loads(row["ip_allowlist"]),
            "revoked": bool(row["revoked"]),
            "created_at": row["created_at"],
            "last_used_at": row["last_used_at"],
        }

    def create(
        self,
        name: str,
        scopes: Sequence[str] = (),
        *,
        tenant: str | None = None,
        expires_at: float | None = None,
        ip_allowlist: Sequence[str] | None = None,
    ) -> tuple[str, dict[str, Any]]:
        prefix = secrets.token_hex(4)
        secret = secrets.token_urlsafe(32)
        key_id = uuid.uuid4().hex
        self._conn.execute(
            "INSERT INTO api_keys VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                key_id,
                name,
                prefix,
                hashlib.sha256(secret.encode()).hexdigest(),
                json.dumps(list(scopes)),
                tenant,
                expires_at,
                json.dumps(list(ip_allowlist or [])),
                0,
                time.time(),
                None,
            ),
        )
        self._conn.commit()
        record = self.get(key_id)
        assert record is not None
        return f"nxk_{prefix}_{secret}", record

    def get(self, key_id: str) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT * FROM api_keys WHERE id=?", (key_id,)).fetchone()
        return self._record(row) if row else None

    def list(self, *, tenant: str | None = None) -> list[dict[str, Any]]:
        if tenant is None:
            rows = self._conn.execute("SELECT * FROM api_keys ORDER BY created_at").fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM api_keys WHERE tenant=? ORDER BY created_at", (tenant,)
            ).fetchall()
        return [self._record(r) for r in rows]

    def verify(
        self,
        plaintext: str,
        *,
        required_scope: str | None = None,
        ip: str | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        parts = plaintext.split("_", 2)
        if len(parts) != 3 or parts[0] != "nxk":
            raise APIKeyError("malformed API key")
        _, prefix, secret = parts
        row = self._conn.execute("SELECT * FROM api_keys WHERE prefix=?", (prefix,)).fetchone()
        if row is None:
            raise APIKeyError("unknown API key")
        digest = hashlib.sha256(secret.encode()).hexdigest()
        if not hmac.compare_digest(digest, row["secret_hash"]):
            raise APIKeyError("invalid API key secret")
        record = self._record(row)
        moment = time.time() if now is None else now
        if record["revoked"]:
            raise APIKeyError("API key revoked")
        if record["expires_at"] is not None and moment >= float(record["expires_at"]):
            raise APIKeyError("API key expired")
        if required_scope is not None and not any(
            permission_matches(s, required_scope) for s in record["scopes"]
        ):
            raise APIKeyError(f"missing scope: {required_scope}")
        if record["ip_allowlist"] and (ip is None or not ip_allowed(ip, record["ip_allowlist"])):
            raise APIKeyError("IP not in allowlist")
        self._conn.execute("UPDATE api_keys SET last_used_at=? WHERE id=?", (moment, record["id"]))
        self._conn.commit()
        record["last_used_at"] = moment
        return record

    def revoke(self, key_id: str) -> bool:
        cur = self._conn.execute(
            "UPDATE api_keys SET revoked=1 WHERE id=? AND revoked=0", (key_id,)
        )
        self._conn.commit()
        return cur.rowcount > 0

    def rotate(self, key_id: str) -> tuple[str, dict[str, Any]]:
        """Create a replacement with the same settings and revoke the old."""
        old = self.get(key_id)
        if old is None:
            raise APIKeyError("unknown API key id")
        plaintext, record = self.create(
            old["name"],
            old["scopes"],
            tenant=old["tenant"],
            expires_at=old["expires_at"],
            ip_allowlist=old["ip_allowlist"],
        )
        self.revoke(key_id)
        return plaintext, record


# --- IP allowlist -----------------------------------------------------------------


def ip_allowed(ip: str, cidrs: Sequence[str]) -> bool:
    """True if ``ip`` is inside any CIDR (bare IPs count as /32 or /128)."""
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for entry in cidrs:
        try:
            network = ipaddress.ip_network(entry, strict=False)
        except ValueError:
            continue
        if address.version == network.version and address in network:
            return True
    return False


class IPAllowlistMiddleware:
    """ASGI middleware: 403 unless client IP passes allow/deny CIDRs.

    Deny list wins. Empty allow list means allow all (minus denies).
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        allow: Sequence[str] = (),
        deny: Sequence[str] = (),
    ) -> None:
        self.app = app
        self.allow = tuple(allow)
        self.deny = tuple(deny)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") in ("http", "websocket"):
            client = scope.get("client") or ("", 0)
            ip = str(client[0])
            blocked = ip_allowed(ip, self.deny) or (
                bool(self.allow) and not ip_allowed(ip, self.allow)
            )
            if blocked:
                body = json.dumps({"error": "forbidden IP"}).encode()
                await send(
                    {
                        "type": "http.response.start",
                        "status": 403,
                        "headers": [
                            (b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode()),
                        ],
                    }
                )
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)


# --- ChaCha20 (RFC 8439) + field encryption -------------------------------------


def _rotl(value: int, bits: int) -> int:
    return ((value << bits) | (value >> (32 - bits))) & 0xFFFFFFFF


def _quarter_round(state: list[int], a: int, b: int, c: int, d: int) -> None:
    state[a] = (state[a] + state[b]) & 0xFFFFFFFF
    state[d] = _rotl(state[d] ^ state[a], 16)
    state[c] = (state[c] + state[d]) & 0xFFFFFFFF
    state[b] = _rotl(state[b] ^ state[c], 12)
    state[a] = (state[a] + state[b]) & 0xFFFFFFFF
    state[d] = _rotl(state[d] ^ state[a], 8)
    state[c] = (state[c] + state[d]) & 0xFFFFFFFF
    state[b] = _rotl(state[b] ^ state[c], 7)


def chacha20_block(key: bytes, nonce: bytes, counter: int) -> bytes:
    """RFC 8439 ChaCha20 block function (32-byte key, 12-byte nonce)."""
    if len(key) != 32 or len(nonce) != 12:
        raise ValueError("ChaCha20 needs a 32-byte key and 12-byte nonce")
    constants = struct.unpack("<4I", b"expand 32-byte k")
    state = [
        *constants,
        *struct.unpack("<8I", key),
        counter & 0xFFFFFFFF,
        *struct.unpack("<3I", nonce),
    ]
    working = list(state)
    for _ in range(10):
        _quarter_round(working, 0, 4, 8, 12)
        _quarter_round(working, 1, 5, 9, 13)
        _quarter_round(working, 2, 6, 10, 14)
        _quarter_round(working, 3, 7, 11, 15)
        _quarter_round(working, 0, 5, 10, 15)
        _quarter_round(working, 1, 6, 11, 12)
        _quarter_round(working, 2, 7, 8, 13)
        _quarter_round(working, 3, 4, 9, 14)
    return struct.pack(
        "<16I", *[((w + s) & 0xFFFFFFFF) for w, s in zip(working, state, strict=True)]
    )


def chacha20_xor(key: bytes, nonce: bytes, data: bytes, counter: int = 1) -> bytes:
    out = bytearray()
    for offset in range(0, len(data), 64):
        block = chacha20_block(key, nonce, counter)
        chunk = data[offset : offset + 64]
        out.extend(b ^ block[i] for i, b in enumerate(chunk))
        counter += 1
    return bytes(out)


class DecryptionError(Exception):
    """Field-encryption token is malformed or fails its MAC."""


def _derive(key: bytes, label: bytes) -> bytes:
    return hmac.new(key, label, hashlib.sha256).digest()


class FieldEncryptor:
    """Authenticated field encryption: ChaCha20 + HMAC-SHA256 (encrypt-then-MAC).

    Token: ``nxe1.<version>.<b64 nonce>.<b64 ciphertext>.<b64 mac>``.
    Encryption/MAC keys are derived per version with HMAC labels.

    This is NOT AES or Fernet and has not been audited; production systems
    should prefer an audited library/KMS. It exists so the framework has a
    dependency-free, tamper-evident default with key rotation.
    """

    def __init__(self, keys: Mapping[int, bytes], current_version: int) -> None:
        if current_version not in keys:
            raise ValueError("current_version must be in keys")
        for version, key in keys.items():
            if len(key) != 32:
                raise ValueError(f"key version {version} must be 32 bytes")
        self._keys = dict(keys)
        self.current_version = current_version

    def encrypt(self, plaintext: str) -> str:
        version = self.current_version
        master = self._keys[version]
        nonce = secrets.token_bytes(12)
        ciphertext = chacha20_xor(_derive(master, b"nxe1-enc"), nonce, plaintext.encode())
        header = f"nxe1.{version}.{base64.b64encode(nonce).decode()}".encode()
        mac = hmac.new(
            _derive(master, b"nxe1-mac"),
            header + b"." + ciphertext,
            hashlib.sha256,
        ).digest()
        return ".".join(
            [
                "nxe1",
                str(version),
                base64.b64encode(nonce).decode(),
                base64.b64encode(ciphertext).decode(),
                base64.b64encode(mac).decode(),
            ]
        )

    def decrypt(self, token: str) -> str:
        parts = token.split(".")
        if len(parts) != 5 or parts[0] != "nxe1":
            raise DecryptionError("malformed token")
        try:
            version = int(parts[1])
            nonce = base64.b64decode(parts[2], validate=True)
            ciphertext = base64.b64decode(parts[3], validate=True)
            mac = base64.b64decode(parts[4], validate=True)
        except ValueError as exc:
            raise DecryptionError("malformed token encoding") from exc
        master = self._keys.get(version)
        if master is None:
            raise DecryptionError(f"unknown key version: {version}")
        header = f"nxe1.{version}.{parts[2]}".encode()
        expected = hmac.new(
            _derive(master, b"nxe1-mac"), header + b"." + ciphertext, hashlib.sha256
        ).digest()
        if not hmac.compare_digest(expected, mac):
            raise DecryptionError("MAC verification failed (tampered token)")
        return chacha20_xor(_derive(master, b"nxe1-enc"), nonce, ciphertext).decode()

    def rotate_token(self, token: str) -> str:
        """Decrypt with the token's version, re-encrypt with current."""
        return self.encrypt(self.decrypt(token))


class EncryptedField:
    """Descriptor-ish helper: transparent encrypt/decrypt on dict or object.

    ``field = EncryptedField(encryptor, "ssn")`` then ``field.set(obj, "123")``
    stores a token under ``ssn`` and ``field.get(obj)`` returns plaintext.
    """

    def __init__(self, encryptor: FieldEncryptor, name: str) -> None:
        self.encryptor = encryptor
        self.name = name

    def get(self, target: Any) -> str | None:
        token = (
            target.get(self.name)
            if isinstance(target, Mapping)
            else getattr(target, self.name, None)
        )
        if token is None:
            return None
        return self.encryptor.decrypt(str(token))

    def set(self, target: Any, plaintext: str | None) -> None:
        token = None if plaintext is None else self.encryptor.encrypt(plaintext)
        if isinstance(target, MutableMapping):
            target[self.name] = token
        else:
            setattr(target, self.name, token)


# --- secrets providers ------------------------------------------------------------


class SecretNotFoundError(KeyError):
    """Requested secret does not exist."""


class EnvSecrets:
    def __init__(self, prefix: str = "", environ: Mapping[str, str] | None = None) -> None:
        self.prefix = prefix
        self._environ = environ if environ is not None else os.environ

    def get(self, name: str, default: str | None = None) -> str | None:
        value = self._environ.get(self.prefix + name, default)
        if value is None and default is None:
            raise SecretNotFoundError(name)
        return value


class FileSecrets:
    """Secrets from a JSON file ``{"name": "value", ...}`` (re-read on get)."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def get(self, name: str, default: str | None = None) -> str | None:
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if name in data:
            return str(data[name])
        if default is None:
            raise SecretNotFoundError(name)
        return default


class VaultSecrets:
    """HashiCorp Vault KV-v2 reader via an injectable transport.

    ``transport(method, url, headers) -> dict``; tests use a mock, so no
    network or real token is needed here.
    """

    def __init__(
        self,
        base_url: str,
        token: str,
        transport: Callable[[str, str, Mapping[str, str]], Mapping[str, Any]],
        *,
        mount: str = "secret",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._token = token
        self._transport = transport
        self.mount = mount

    def get(self, path: str, key: str = "value") -> str:
        url = f"{self.base_url}/v1/{self.mount}/data/{path.lstrip('/')}"
        response = self._transport("GET", url, {"X-Vault-Token": self._token})
        try:
            return str(response["data"]["data"][key])
        except (KeyError, TypeError) as exc:
            raise SecretNotFoundError(path) from exc


# --- password policy + lockout ----------------------------------------------------


class PasswordPolicy:
    """Validate passwords; history stores sha256 hashes via hash_for_history
    (callers persist those hashes alongside their real password hasher)."""

    def __init__(
        self,
        *,
        min_length: int = 12,
        require_upper: bool = True,
        require_lower: bool = True,
        require_digit: bool = True,
        require_symbol: bool = False,
        history_hashes: Sequence[str] = (),
        breach_checker: Callable[[str], bool] | None = None,
    ) -> None:
        self.min_length = min_length
        self.require_upper = require_upper
        self.require_lower = require_lower
        self.require_digit = require_digit
        self.require_symbol = require_symbol
        self.history_hashes = tuple(history_hashes)
        self.breach_checker = breach_checker

    @staticmethod
    def hash_for_history(password: str) -> str:
        return hashlib.sha256(password.encode()).hexdigest()

    def check_history(self, password: str) -> bool:
        """True if the password was used before."""
        digest = self.hash_for_history(password)
        return any(hmac.compare_digest(digest, h) for h in self.history_hashes)

    def validate(self, password: str) -> list[str]:
        errors: list[str] = []
        if len(password) < self.min_length:
            errors.append(f"must be at least {self.min_length} characters")
        if self.require_upper and not any(c.isupper() for c in password):
            errors.append("must contain an uppercase letter")
        if self.require_lower and not any(c.islower() for c in password):
            errors.append("must contain a lowercase letter")
        if self.require_digit and not any(c.isdigit() for c in password):
            errors.append("must contain a digit")
        if self.require_symbol and password.isalnum():
            errors.append("must contain a symbol")
        if self.check_history(password):
            errors.append("must not reuse a previous password")
        if self.breach_checker is not None and self.breach_checker(password):
            errors.append("appears in a known breach corpus")
        return errors


class LockoutTracker:
    """Failed-login lockout with an anomaly callback on lock."""

    def __init__(
        self,
        *,
        max_attempts: int = 5,
        lockout_seconds: float = 900.0,
        clock: Callable[[], float] = time.time,
        on_anomaly: Callable[[str, int], None] | None = None,
    ) -> None:
        self.max_attempts = max_attempts
        self.lockout_seconds = lockout_seconds
        self._clock = clock
        self._on_anomaly = on_anomaly
        self._failures: dict[str, int] = {}
        self._locked_until: dict[str, float] = {}

    def is_locked(self, account: str) -> bool:
        until = self._locked_until.get(account)
        if until is None:
            return False
        if self._clock() >= until:
            del self._locked_until[account]
            self._failures.pop(account, None)
            return False
        return True

    def record_failure(self, account: str) -> bool:
        """Record a failure; returns True if the account is now locked."""
        count = self._failures.get(account, 0) + 1
        self._failures[account] = count
        if count >= self.max_attempts:
            self._locked_until[account] = self._clock() + self.lockout_seconds
            if self._on_anomaly is not None:
                self._on_anomaly(account, count)
            return True
        return False

    def record_success(self, account: str) -> None:
        self._failures.pop(account, None)
        self._locked_until.pop(account, None)

    def failures(self, account: str) -> int:
        return self._failures.get(account, 0)


# --- CSP / security headers ---------------------------------------------------------


def build_csp(directives: Mapping[str, Sequence[str] | str]) -> str:
    parts: list[str] = []
    for name, sources in directives.items():
        values = sources if isinstance(sources, str) else " ".join(sources)
        parts.append(f"{name} {values}".strip())
    return "; ".join(parts)


def security_headers(csp: str | None = None) -> dict[str, str]:
    headers = {
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
        "Content-Security-Policy": csp
        or build_csp(
            {
                "default-src": ["'self'"],
                "object-src": ["'none'"],
                "base-uri": ["'self'"],
                "frame-ancestors": ["'none'"],
            }
        ),
    }
    return headers


# --- webhooks -----------------------------------------------------------------------


def sign_webhook(secret: str, payload: bytes, timestamp: int | None = None) -> str:
    ts = int(time.time()) if timestamp is None else timestamp
    signature = hmac.new(secret.encode(), f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()
    return f"t={ts},v1={signature}"


def verify_webhook(
    secret: str,
    payload: bytes,
    header: str,
    *,
    tolerance: float = 300.0,
    now: float | None = None,
) -> bool:
    """Verify signature + replay window (timestamp within tolerance)."""
    fields: dict[str, str] = {}
    for part in header.split(","):
        if "=" in part:
            key, value = part.split("=", 1)
            fields[key.strip()] = value.strip()
    try:
        ts = int(fields["t"])
    except (KeyError, ValueError):
        return False
    moment = time.time() if now is None else now
    if abs(moment - ts) > tolerance:
        return False
    expected = hmac.new(secret.encode(), f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, fields.get("v1", ""))


def deliver_webhook(
    url: str,
    payload: bytes,
    secret: str,
    transport: Callable[[str, bytes, Mapping[str, str]], int],
    *,
    retries: int = 3,
    queue: list[dict[str, Any]] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], float] = time.time,
) -> dict[str, Any]:
    """Deliver with exponential backoff; transport returns HTTP status.

    ``sleep`` is injectable so tests never really sleep. On final failure
    the job is appended to ``queue`` (dead-letter) when provided.
    """
    header = sign_webhook(secret, payload, int(now()))
    headers = {"Content-Type": "application/json", "X-Spanstack-Signature": header}
    attempts = 0
    last_status: int | None = None
    for attempt in range(retries + 1):
        attempts += 1
        try:
            last_status = transport(url, payload, headers)
        except Exception:  # transport failure counts as a failed attempt
            last_status = None
        if last_status is not None and 200 <= last_status < 300:
            return {"delivered": True, "attempts": attempts, "status": last_status}
        if attempt < retries:
            sleep(float(2**attempt))
    result = {"delivered": False, "attempts": attempts, "status": last_status}
    if queue is not None:
        queue.append({"url": url, "payload": payload, "headers": headers, **result})
    return result


# --- data classification --------------------------------------------------------------


class DataClassification(Enum):
    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"
    RESTRICTED = "restricted"


_classification_registry: dict[str, DataClassification] = {}


def classify_field(name: str, classification: DataClassification) -> DataClassification:
    _classification_registry[name] = classification
    return classification


def field_classification(name: str) -> DataClassification:
    return _classification_registry.get(name, DataClassification.INTERNAL)


def classification_registry() -> dict[str, DataClassification]:
    return dict(_classification_registry)


__all__ = [
    "APIKeyError",
    "APIKeyManager",
    "DataClassification",
    "DecryptionError",
    "EncryptedField",
    "EnvSecrets",
    "FieldEncryptor",
    "FileSecrets",
    "IPAllowlistMiddleware",
    "LockoutTracker",
    "PasswordPolicy",
    "Policy",
    "PolicyEngine",
    "RBACEngine",
    "Role",
    "SecretNotFoundError",
    "VaultSecrets",
    "build_csp",
    "chacha20_block",
    "chacha20_xor",
    "classification_registry",
    "classify_field",
    "deliver_webhook",
    "field_classification",
    "ip_allowed",
    "permission_matches",
    "security_headers",
    "sign_webhook",
    "verify_webhook",
]
