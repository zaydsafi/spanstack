# Enterprise identity (Milestone 11): TOTP MFA + recovery codes, OIDC
# (discovery, PKCE, RS256 ID-token validation with a mock IdP for tests),
# a documented SAML SUBSET, SCIM provisioning, and session management.
# LDAP and WebAuthn are PLANNED stubs that raise NotImplementedError.
# Stdlib only; no real secrets anywhere in this module.
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import secrets
import time
import urllib.parse
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

# --- small encoding helpers ---------------------------------------------------


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _b64url_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _int_to_bytes(value: int) -> bytes:
    return value.to_bytes((value.bit_length() + 7) // 8 or 1, "big")


# --- TOTP (RFC 6238) ------------------------------------------------------------


def generate_totp_secret() -> str:
    """A fresh base32 TOTP secret (160 bits)."""
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _totp_at(secret: str, counter: int, digits: int) -> str:
    key = base64.b32decode(secret.upper() + "=" * (-len(secret) % 8))
    digest = hmac.new(key, counter.to_bytes(8, "big"), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = int.from_bytes(digest[offset : offset + 4], "big") & 0x7FFFFFFF
    return str(code % (10**digits)).zfill(digits)


def totp_code(secret: str, *, at: float | None = None, digits: int = 6, period: int = 30) -> str:
    moment = time.time() if at is None else at
    return _totp_at(secret, int(moment // period), digits)


def verify_totp(
    secret: str,
    code: str,
    *,
    at: float | None = None,
    digits: int = 6,
    period: int = 30,
    window: int = 1,
) -> bool:
    """Constant-time check allowing ``window`` periods of clock skew.

    Note: this does not prevent replay inside the validity window; callers
    that need replay resistance should remember the last accepted counter.
    """
    moment = time.time() if at is None else at
    counter = int(moment // period)
    candidate = str(code).strip()
    return any(
        hmac.compare_digest(_totp_at(secret, counter + delta, digits), candidate)
        for delta in range(-window, window + 1)
    )


def provisioning_uri(secret: str, account: str, issuer: str) -> str:
    label = urllib.parse.quote(f"{issuer}:{account}", safe="")
    query = urllib.parse.urlencode(
        {"secret": secret, "issuer": issuer, "algorithm": "SHA1", "digits": 6, "period": 30}
    )
    return f"otpauth://totp/{label}?{query}"


# --- recovery codes -------------------------------------------------------------

_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _hash_recovery(code: str) -> str:
    normalized = code.replace("-", "").replace(" ", "").upper()
    return hashlib.sha256(normalized.encode()).hexdigest()


def generate_recovery_codes(n: int = 10) -> tuple[list[str], list[str]]:
    """Return (plain codes to show once, sha256 hashes to store)."""
    plain: list[str] = []
    for _ in range(n):
        raw = "".join(secrets.choice(_ALPHABET) for _ in range(10))
        plain.append(f"{raw[:5]}-{raw[5:]}")
    return plain, [_hash_recovery(c) for c in plain]


def verify_and_consume_recovery(code: str, hashed: Sequence[str]) -> list[str] | None:
    """If ``code`` matches a stored hash, return the remaining hashes.

    Returns None when the code does not match (including reuse of an
    already-consumed code, since its hash is gone).
    """
    digest = _hash_recovery(code)
    remaining = list(hashed)
    for stored in hashed:
        if hmac.compare_digest(stored, digest):
            remaining.remove(stored)
            return remaining
    return None


# --- RSA (mock IdP + RS256 verification) ----------------------------------------


def _is_probable_prime(n: int, rounds: int = 16) -> bool:
    if n < 2:
        return False
    small = (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37)
    for p in small:
        if n % p == 0:
            return n == p
    d, r = n - 1, 0
    while d % 2 == 0:
        d //= 2
        r += 1
    for _ in range(rounds):
        a = secrets.randbelow(n - 3) + 2
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _generate_prime(bits: int) -> int:
    while True:
        candidate = secrets.randbits(bits) | (1 << (bits - 1)) | 1
        if _is_probable_prime(candidate):
            return candidate


@dataclass(frozen=True)
class RSAKeyPair:
    n: int
    e: int
    d: int

    @property
    def public(self) -> tuple[int, int]:
        return (self.n, self.e)


def generate_rsa_keypair(bits: int = 1024) -> RSAKeyPair:
    """Generate an RSA keypair (Miller-Rabin). For tests/mock IdPs.

    Production keys must come from an audited KMS/HSM, not this helper.
    """
    e = 65537
    while True:
        p = _generate_prime(bits // 2)
        q = _generate_prime(bits - bits // 2)
        if p == q:
            continue
        phi = (p - 1) * (q - 1)
        if math.gcd(e, phi) != 1:
            continue
        return RSAKeyPair(n=p * q, e=e, d=pow(e, -1, phi))


_SHA256_DER_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")


def _pkcs1_v15_encode(message: bytes, key_bytes: int) -> bytes:
    digest_info = _SHA256_DER_PREFIX + hashlib.sha256(message).digest()
    padding = b"\xff" * (key_bytes - len(digest_info) - 3)
    return b"\x00\x01" + padding + b"\x00" + digest_info


def _rsa_sign_sha256(message: bytes, private: RSAKeyPair) -> bytes:
    key_bytes = (private.n.bit_length() + 7) // 8
    encoded = _pkcs1_v15_encode(message, key_bytes)
    return pow(int.from_bytes(encoded, "big"), private.d, private.n).to_bytes(key_bytes, "big")


def _rsa_verify_sha256(message: bytes, signature: bytes, public: tuple[int, int]) -> bool:
    n, e = public
    key_bytes = (n.bit_length() + 7) // 8
    if len(signature) != key_bytes:
        return False
    recovered = pow(int.from_bytes(signature, "big"), e, n).to_bytes(key_bytes, "big")
    return hmac.compare_digest(recovered, _pkcs1_v15_encode(message, key_bytes))


def jwk_from_public(n: int, e: int, kid: str) -> dict[str, Any]:
    return {
        "kty": "RSA",
        "kid": kid,
        "use": "sig",
        "alg": "RS256",
        "n": _b64url(_int_to_bytes(n)),
        "e": _b64url(_int_to_bytes(e)),
    }


def sign_rs256(claims: Mapping[str, Any], private: RSAKeyPair, kid: str) -> str:
    """Mock-IdP helper: sign a JWT with RS256."""
    header = {"alg": "RS256", "typ": "JWT", "kid": kid}
    signing_input = (
        _b64url(json.dumps(header, separators=(",", ":")).encode())
        + "."
        + _b64url(json.dumps(dict(claims), separators=(",", ":")).encode())
    )
    return signing_input + "." + _b64url(_rsa_sign_sha256(signing_input.encode(), private))


# --- OIDC -----------------------------------------------------------------------


class OIDCError(Exception):
    """OIDC discovery, exchange, or ID-token validation failure."""


@dataclass
class OIDCConfig:
    issuer: str
    client_id: str
    redirect_uri: str
    authorization_endpoint: str = ""
    token_endpoint: str = ""
    jwks_uri: str = ""
    userinfo_endpoint: str = ""
    scopes: tuple[str, ...] = ("openid", "profile", "email")


def parse_discovery(
    doc: Mapping[str, Any], *, client_id: str = "", redirect_uri: str = ""
) -> OIDCConfig:
    try:
        return OIDCConfig(
            issuer=str(doc["issuer"]),
            client_id=client_id,
            redirect_uri=redirect_uri,
            authorization_endpoint=str(doc["authorization_endpoint"]),
            token_endpoint=str(doc["token_endpoint"]),
            jwks_uri=str(doc["jwks_uri"]),
            userinfo_endpoint=str(doc.get("userinfo_endpoint", "")),
        )
    except KeyError as exc:
        raise OIDCError(f"discovery document missing {exc}") from exc


def pkce_pair() -> tuple[str, str]:
    """Return (code_verifier, S256 code_challenge)."""
    verifier = _b64url(secrets.token_bytes(32))
    challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
    return verifier, challenge


def authorization_url(config: OIDCConfig, *, state: str, nonce: str, code_challenge: str) -> str:
    query = urllib.parse.urlencode(
        {
            "response_type": "code",
            "client_id": config.client_id,
            "redirect_uri": config.redirect_uri,
            "scope": " ".join(config.scopes),
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
    )
    return f"{config.authorization_endpoint}?{query}"


# transport(url, form_data, headers) -> parsed JSON dict
Transport = Callable[[str, Mapping[str, str], Mapping[str, str]], Mapping[str, Any]]


def exchange_code(
    config: OIDCConfig,
    code: str,
    code_verifier: str,
    transport: Transport,
    *,
    client_secret: str | None = None,
) -> dict[str, Any]:
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": config.redirect_uri,
        "client_id": config.client_id,
        "code_verifier": code_verifier,
    }
    if client_secret:
        data["client_secret"] = client_secret
    response = transport(
        config.token_endpoint, data, {"Content-Type": "application/x-www-form-urlencoded"}
    )
    if "error" in response:
        raise OIDCError(f"token endpoint error: {response['error']}")
    if "id_token" not in response:
        raise OIDCError("token response has no id_token")
    return dict(response)


def validate_id_token(
    token: str,
    jwks: Mapping[str, Any],
    *,
    issuer: str,
    audience: str,
    nonce: str | None = None,
    now: float | None = None,
    leeway: float = 60.0,
) -> dict[str, Any]:
    """Validate an RS256 ID token. Algorithm is pinned: ``none`` and
    symmetric algorithms (HS256 confusion) are rejected outright."""
    parts = token.split(".")
    if len(parts) != 3:
        raise OIDCError("malformed JWT")
    try:
        header = json.loads(_b64url_decode(parts[0]))
        claims = json.loads(_b64url_decode(parts[1]))
        signature = _b64url_decode(parts[2])
    except (ValueError, json.JSONDecodeError) as exc:
        raise OIDCError("malformed JWT encoding") from exc
    if header.get("alg") != "RS256":
        raise OIDCError(f"rejected alg: {header.get('alg')!r} (RS256 only)")
    keys = jwks.get("keys", [])
    kid = header.get("kid")
    jwk = next((k for k in keys if k.get("kid") == kid), None)
    if jwk is None and len(keys) == 1 and kid is None:
        jwk = keys[0]
    if jwk is None or jwk.get("kty") != "RSA":
        raise OIDCError("no matching RSA key in JWKS")
    n = int.from_bytes(_b64url_decode(str(jwk["n"])), "big")
    e = int.from_bytes(_b64url_decode(str(jwk["e"])), "big")
    signing_input = f"{parts[0]}.{parts[1]}".encode()
    if not _rsa_verify_sha256(signing_input, signature, (n, e)):
        raise OIDCError("signature verification failed")
    moment = time.time() if now is None else now
    if claims.get("iss") != issuer:
        raise OIDCError("issuer mismatch")
    aud = claims.get("aud")
    audiences = aud if isinstance(aud, list) else [aud]
    if audience not in audiences:
        raise OIDCError("audience mismatch")
    exp = claims.get("exp")
    if not isinstance(exp, (int, float)) or moment > float(exp) + leeway:
        raise OIDCError("token expired")
    iat = claims.get("iat")
    if isinstance(iat, (int, float)) and float(iat) > moment + leeway:
        raise OIDCError("token issued in the future")
    if nonce is not None and claims.get("nonce") != nonce:
        raise OIDCError("nonce mismatch")
    return dict(claims)


# Provider endpoint/scope shapes only — no secrets, client ids are the app's.
OAUTH_PRESETS: dict[str, dict[str, Any]] = {
    "google": {
        "issuer": "https://accounts.google.com",
        "authorization_endpoint": "https://accounts.google.com/o/oauth2/v2/auth",
        "token_endpoint": "https://oauth2.googleapis.com/token",
        "jwks_uri": "https://www.googleapis.com/oauth2/v3/certs",
        "userinfo_endpoint": "https://openidconnect.googleapis.com/v1/userinfo",
        "scopes": ("openid", "profile", "email"),
    },
    "microsoft": {
        "issuer": "https://login.microsoftonline.com/common/v2.0",
        "authorization_endpoint": (
            "https://login.microsoftonline.com/common/oauth2/v2.0/authorize"
        ),
        "token_endpoint": "https://login.microsoftonline.com/common/oauth2/v2.0/token",
        "jwks_uri": "https://login.microsoftonline.com/common/discovery/v2.0/keys",
        "userinfo_endpoint": "https://graph.microsoft.com/oidc/userinfo",
        "scopes": ("openid", "profile", "email"),
    },
    "github": {
        # GitHub is OAuth2, not OIDC: no ID token/JWKS; use userinfo only.
        "issuer": "https://github.com",
        "authorization_endpoint": "https://github.com/login/oauth/authorize",
        "token_endpoint": "https://github.com/login/oauth/access_token",
        "jwks_uri": "",
        "userinfo_endpoint": "https://api.github.com/user",
        "scopes": ("read:user", "user:email"),
    },
}


# --- SAML SUBSET ------------------------------------------------------------------
#
# SUBSET, not a full SAML implementation: AuthnRequest building, response
# parsing with XXE rejection, Conditions/audience checks, and an RSA-SHA256
# signature over the canonical SignedInfo element bytes (ElementTree
# serialization) for the mock IdP. Real deployments need a vetted SAML
# library (XML canonicalization, assertion encryption, metadata, etc.).

_SAML_NS = {
    "samlp": "urn:oasis:names:tc:SAML:2.0:protocol",
    "saml": "urn:oasis:names:tc:SAML:2.0:assertion",
    "ds": "http://www.w3.org/2000/09/xmldsig#",
}
for _prefix, _uri in _SAML_NS.items():
    ET.register_namespace(_prefix, _uri)


class SAMLError(Exception):
    """SAML subset parsing/validation failure."""


def build_authn_request(
    entity_id: str,
    acs_url: str,
    destination: str,
    *,
    request_id: str | None = None,
    issue_instant: str | None = None,
) -> str:
    rid = request_id or ("_" + uuid.uuid4().hex)
    instant = issue_instant or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    root = ET.Element(
        f"{{{_SAML_NS['samlp']}}}AuthnRequest",
        {
            "ID": rid,
            "Version": "2.0",
            "IssueInstant": instant,
            "Destination": destination,
            "AssertionConsumerServiceURL": acs_url,
            "ProtocolBinding": "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST",
        },
    )
    issuer = ET.SubElement(root, f"{{{_SAML_NS['saml']}}}Issuer")
    issuer.text = entity_id
    name_id_policy = ET.SubElement(root, f"{{{_SAML_NS['samlp']}}}NameIDPolicy")
    name_id_policy.set("Format", "urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress")
    name_id_policy.set("AllowCreate", "true")
    return ET.tostring(root, encoding="unicode", xml_declaration=True)


def _parse_saml_time(value: str) -> float:
    cleaned = value.strip().replace("Z", "+00:00")
    return datetime.fromisoformat(cleaned).timestamp()


def parse_saml_response(
    xml_data: bytes | str,
    *,
    expected_issuer: str | None = None,
    expected_audience: str | None = None,
    trusted_key: tuple[int, int] | None = None,
    require_signature: bool = False,
    now: float | None = None,
) -> dict[str, Any]:
    """Parse/validate a SAML response (SUBSET; see module note above).

    Rejects DOCTYPE/ENTITY declarations (XXE / billion-laughs), checks
    Conditions NotBefore/NotOnOrAfter and audience restriction, and — when
    ``trusted_key`` (n, e) is given — verifies the RSA-SHA256
    SignatureValue over the SignedInfo element bytes.
    """
    raw = xml_data.encode() if isinstance(xml_data, str) else xml_data
    lowered = raw.lower()
    if b"<!doctype" in lowered or b"<!entity" in lowered:
        raise SAMLError("DOCTYPE/ENTITY declarations are rejected (XXE)")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise SAMLError(f"malformed XML: {exc}") from exc
    assertion = root.find(f".//{{{_SAML_NS['saml']}}}Assertion")
    if assertion is None:
        raise SAMLError("no Assertion in response")
    issuer_el = assertion.find(f"{{{_SAML_NS['saml']}}}Issuer")
    issuer = issuer_el.text.strip() if issuer_el is not None and issuer_el.text else ""
    if expected_issuer is not None and issuer != expected_issuer:
        raise SAMLError("issuer mismatch")
    moment = time.time() if now is None else now
    conditions = assertion.find(f"{{{_SAML_NS['saml']}}}Conditions")
    if conditions is not None:
        not_before = conditions.get("NotBefore")
        not_on_or_after = conditions.get("NotOnOrAfter")
        if not_before and moment < _parse_saml_time(not_before):
            raise SAMLError("assertion not yet valid")
        if not_on_or_after and moment >= _parse_saml_time(not_on_or_after):
            raise SAMLError("assertion expired")
        if expected_audience is not None:
            audiences = [
                el.text.strip()
                for el in conditions.findall(
                    f"{{{_SAML_NS['saml']}}}AudienceRestriction/{{{_SAML_NS['saml']}}}Audience"
                )
                if el.text
            ]
            if expected_audience not in audiences:
                raise SAMLError("audience mismatch")
    signature_el = assertion.find(f"{{{_SAML_NS['ds']}}}Signature")
    if require_signature and signature_el is None:
        raise SAMLError("signature required but missing")
    if trusted_key is not None:
        if signature_el is None:
            raise SAMLError("signature required but missing")
        signed_info = signature_el.find(f"{{{_SAML_NS['ds']}}}SignedInfo")
        value_el = signature_el.find(f"{{{_SAML_NS['ds']}}}SignatureValue")
        if signed_info is None or value_el is None or not value_el.text:
            raise SAMLError("incomplete signature")
        try:
            signature = base64.b64decode("".join(value_el.text.split()))
        except ValueError as exc:
            raise SAMLError("invalid SignatureValue encoding") from exc
        if not _rsa_verify_sha256(ET.tostring(signed_info), signature, trusted_key):
            raise SAMLError("signature verification failed")
    name_id_el = assertion.find(f"{{{_SAML_NS['saml']}}}Subject/{{{_SAML_NS['saml']}}}NameID")
    name_id = name_id_el.text.strip() if name_id_el is not None and name_id_el.text else ""
    attributes: dict[str, list[str]] = {}
    for attr in assertion.findall(
        f"{{{_SAML_NS['saml']}}}AttributeStatement/{{{_SAML_NS['saml']}}}Attribute"
    ):
        attr_name = attr.get("Name", "")
        values = [v.text or "" for v in attr.findall(f"{{{_SAML_NS['saml']}}}AttributeValue")]
        attributes[attr_name] = values
    authn = assertion.find(f"{{{_SAML_NS['saml']}}}AuthnStatement")
    session_index = authn.get("SessionIndex") if authn is not None else None
    return {
        "name_id": name_id,
        "issuer": issuer,
        "attributes": attributes,
        "session_index": session_index,
    }


def build_saml_response(
    *,
    issuer: str,
    name_id: str,
    audience: str,
    attributes: Mapping[str, Sequence[str]] | None = None,
    session_index: str | None = None,
    not_before: float | None = None,
    not_on_or_after: float | None = None,
) -> str:
    """Mock-IdP helper: build an unsigned SAML response (SUBSET shape)."""
    moment = time.time()
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    nb = datetime.fromtimestamp(not_before or moment - 60, UTC).strftime(fmt)
    noa = datetime.fromtimestamp(not_on_or_after or moment + 300, UTC).strftime(fmt)
    root = ET.Element(
        f"{{{_SAML_NS['samlp']}}}Response",
        {"ID": "_" + uuid.uuid4().hex, "Version": "2.0"},
    )
    assertion = ET.SubElement(
        root, f"{{{_SAML_NS['saml']}}}Assertion", {"ID": "_" + uuid.uuid4().hex, "Version": "2.0"}
    )
    issuer_el = ET.SubElement(assertion, f"{{{_SAML_NS['saml']}}}Issuer")
    issuer_el.text = issuer
    subject = ET.SubElement(assertion, f"{{{_SAML_NS['saml']}}}Subject")
    name_el = ET.SubElement(subject, f"{{{_SAML_NS['saml']}}}NameID")
    name_el.text = name_id
    conditions = ET.SubElement(
        assertion,
        f"{{{_SAML_NS['saml']}}}Conditions",
        {"NotBefore": nb, "NotOnOrAfter": noa},
    )
    restriction = ET.SubElement(conditions, f"{{{_SAML_NS['saml']}}}AudienceRestriction")
    audience_el = ET.SubElement(restriction, f"{{{_SAML_NS['saml']}}}Audience")
    audience_el.text = audience
    authn = ET.SubElement(
        assertion,
        f"{{{_SAML_NS['saml']}}}AuthnStatement",
        {"SessionIndex": session_index or uuid.uuid4().hex},
    )
    authn.set("AuthnInstant", datetime.fromtimestamp(moment, UTC).strftime(fmt))
    if attributes:
        statement = ET.SubElement(assertion, f"{{{_SAML_NS['saml']}}}AttributeStatement")
        for attr_name, values in attributes.items():
            attr = ET.SubElement(statement, f"{{{_SAML_NS['saml']}}}Attribute", {"Name": attr_name})
            for value in values:
                value_el = ET.SubElement(attr, f"{{{_SAML_NS['saml']}}}AttributeValue")
                value_el.text = value
    return ET.tostring(root, encoding="unicode", xml_declaration=True)


def sign_saml_response(xml_data: str, private: RSAKeyPair) -> str:
    """Mock-IdP helper: insert a verifiable SUBSET signature (see above)."""
    root = ET.fromstring(xml_data.encode())
    assertion = root.find(f".//{{{_SAML_NS['saml']}}}Assertion")
    if assertion is None:
        raise SAMLError("no Assertion to sign")
    signature = ET.Element(f"{{{_SAML_NS['ds']}}}Signature")
    signed_info = ET.SubElement(signature, f"{{{_SAML_NS['ds']}}}SignedInfo")
    method = ET.SubElement(signed_info, f"{{{_SAML_NS['ds']}}}SignatureMethod")
    method.set("Algorithm", "http://www.w3.org/2001/04/xmldsig-more#rsa-sha256")
    reference = ET.SubElement(signed_info, f"{{{_SAML_NS['ds']}}}Reference")
    reference.set("URI", "#" + assertion.get("ID", ""))
    value_el = ET.SubElement(signature, f"{{{_SAML_NS['ds']}}}SignatureValue")
    value_el.text = base64.b64encode(_rsa_sign_sha256(ET.tostring(signed_info), private)).decode()
    issuer_el = assertion.find(f"{{{_SAML_NS['saml']}}}Issuer")
    index = list(assertion).index(issuer_el) + 1 if issuer_el is not None else 0
    assertion.insert(index, signature)
    return ET.tostring(root, encoding="unicode", xml_declaration=True)


# --- PLANNED stubs (not faked) ----------------------------------------------------


class LDAPProvider:
    """PLANNED: LDAP/Active Directory bind + search. Not implemented."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        raise NotImplementedError(
            "PLANNED: LDAPProvider is not implemented yet; use OIDC/SAML or a vetted LDAP library."
        )


class WebAuthnProvider:
    """PLANNED: WebAuthn/passkeys. Not implemented."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        raise NotImplementedError(
            "PLANNED: WebAuthnProvider is not implemented yet; use TOTP or "
            "a vetted WebAuthn library."
        )


# --- SCIM 2.0 provisioning (subset) -----------------------------------------------


class SCIMService:
    """In-memory SCIM /Users service.

    ``handle(method, path, headers, body) -> (status, dict)`` with Bearer
    token auth, userName filter subset, and SCIM error shape.
    """

    def __init__(self, token: str, users: dict[str, dict[str, Any]] | None = None) -> None:
        self._token = token
        self.users: dict[str, dict[str, Any]] = users if users is not None else {}

    @staticmethod
    def _error(status: int, detail: str, scim_type: str | None = None) -> tuple[int, dict]:
        body: dict[str, Any] = {
            "schemas": ["urn:ietf:params:scim:api:messages:2.0:Error"],
            "status": str(status),
            "detail": detail,
        }
        if scim_type:
            body["scimType"] = scim_type
        return status, body

    def _resource(self, user: dict[str, Any]) -> dict[str, Any]:
        return {"schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"], **user}

    def handle(
        self,
        method: str,
        path: str,
        headers: Mapping[str, str] | None = None,
        body: Mapping[str, Any] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        headers_l = {k.lower(): v for k, v in (headers or {}).items()}
        auth = headers_l.get("authorization", "")
        if not hmac.compare_digest(auth, f"Bearer {self._token}"):
            return self._error(401, "missing or invalid bearer token")
        parsed = urllib.parse.urlparse(path)
        segments = [s for s in parsed.path.split("/") if s]
        # Accept /Users, /scim/v2/Users, etc.: find the Users segment.
        if "Users" not in segments:
            return self._error(404, "unknown SCIM resource")
        idx = segments.index("Users")
        rest = segments[idx + 1 :]
        query = urllib.parse.parse_qs(parsed.query)
        method = method.upper()
        payload = dict(body or {})

        if not rest:
            if method == "POST":
                user_name = payload.get("userName")
                if not user_name:
                    return self._error(400, "userName is required", "invalidValue")
                if any(u.get("userName") == user_name for u in self.users.values()):
                    return self._error(409, "userName already exists", "uniqueness")
                user = dict(payload)
                user["id"] = uuid.uuid4().hex
                user.setdefault("active", True)
                self.users[user["id"]] = user
                return 201, self._resource(user)
            if method == "GET":
                users = list(self.users.values())
                filter_expr = (query.get("filter") or [""])[0]
                match = re_filter(filter_expr)
                if match is not None:
                    users = [u for u in users if u.get("userName") == match]
                elif filter_expr:
                    return self._error(400, "unsupported filter", "invalidFilter")
                return 200, {
                    "schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"],
                    "totalResults": len(users),
                    "startIndex": 1,
                    "itemsPerPage": len(users),
                    "Resources": [self._resource(u) for u in users],
                }
            return self._error(405, "method not allowed")

        user_id = urllib.parse.unquote(rest[0])
        existing = self.users.get(user_id)
        if existing is None:
            return self._error(404, "user not found")
        if method == "GET":
            return 200, self._resource(existing)
        if method == "PUT":
            replaced = dict(payload)
            replaced["id"] = user_id
            replaced.setdefault("active", existing.get("active", True))
            self.users[user_id] = replaced
            return 200, self._resource(replaced)
        if method == "PATCH":
            for operation in payload.get("Operations", []):
                if str(operation.get("op", "")).lower() in ("replace", "add"):
                    value = operation.get("value")
                    path_attr = operation.get("path")
                    if isinstance(value, Mapping) and not path_attr:
                        existing.update(value)
                    elif path_attr:
                        existing[str(path_attr)] = value
            # Also accept a flat patch body (active=false deactivation).
            for key, value in payload.items():
                if key not in ("Operations", "schemas"):
                    existing[key] = value
            return 200, self._resource(existing)
        if method == "DELETE":
            del self.users[user_id]
            return 204, {}
        return self._error(405, "method not allowed")


def re_filter(filter_expr: str) -> str | None:
    """Parse the supported filter subset: ``userName eq "..."``."""
    import re

    match = re.match(r'^\s*userName\s+eq\s+"([^"]*)"\s*$', filter_expr)
    return match.group(1) if match else None


# --- sessions ---------------------------------------------------------------------


@dataclass
class Session:
    id: str
    user_id: str
    device: str = ""
    ip: str = ""
    created_at: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)


class SessionManager:
    """In-memory sessions with idle/absolute timeouts.

    Concurrent-session limit: creating beyond ``max_sessions`` evicts the
    oldest session for that user (documented choice, not an error).
    """

    def __init__(self, max_sessions: int = 5) -> None:
        self.max_sessions = max_sessions
        self._sessions: dict[str, Session] = {}

    def create(
        self, user_id: str, device: str = "", ip: str = "", *, now: float | None = None
    ) -> Session:
        moment = time.time() if now is None else now
        existing = sorted(
            (s for s in self._sessions.values() if s.user_id == user_id),
            key=lambda s: s.created_at,
        )
        while len(existing) >= self.max_sessions and existing:
            oldest = existing.pop(0)
            del self._sessions[oldest.id]
        session = Session(
            id=secrets.token_urlsafe(32),
            user_id=user_id,
            device=device,
            ip=ip,
            created_at=moment,
            last_seen=moment,
        )
        self._sessions[session.id] = session
        return session

    def list(self, user_id: str) -> list[Session]:
        return sorted(
            (s for s in self._sessions.values() if s.user_id == user_id),
            key=lambda s: s.created_at,
        )

    def revoke(self, session_id: str) -> bool:
        return self._sessions.pop(session_id, None) is not None

    def revoke_all(self, user_id: str) -> int:
        ids = [s.id for s in self._sessions.values() if s.user_id == user_id]
        for session_id in ids:
            del self._sessions[session_id]
        return len(ids)

    def validate(
        self,
        session_id: str,
        *,
        idle_timeout: float = 1800.0,
        absolute_timeout: float = 86400.0,
        now: float | None = None,
    ) -> Session | None:
        """Return the session (touching last_seen) or None if expired."""
        session = self._sessions.get(session_id)
        if session is None:
            return None
        moment = time.time() if now is None else now
        if moment - session.created_at > absolute_timeout:
            del self._sessions[session_id]
            return None
        if moment - session.last_seen > idle_timeout:
            del self._sessions[session_id]
            return None
        session.last_seen = moment
        return session


__all__ = [
    "OAUTH_PRESETS",
    "LDAPProvider",
    "OIDCConfig",
    "OIDCError",
    "RSAKeyPair",
    "SAMLError",
    "SCIMService",
    "Session",
    "SessionManager",
    "WebAuthnProvider",
    "authorization_url",
    "build_authn_request",
    "build_saml_response",
    "exchange_code",
    "generate_recovery_codes",
    "generate_rsa_keypair",
    "generate_totp_secret",
    "jwk_from_public",
    "parse_discovery",
    "parse_saml_response",
    "pkce_pair",
    "provisioning_uri",
    "sign_rs256",
    "sign_saml_response",
    "totp_code",
    "validate_id_token",
    "verify_and_consume_recovery",
    "verify_totp",
]
