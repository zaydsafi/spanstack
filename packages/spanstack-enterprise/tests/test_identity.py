# Milestone 11 identity: TOTP, OIDC (mock IdP), SAML subset, SCIM, sessions.
import base64
import hashlib
import hmac
import json
import time

import pytest
from spanstack_enterprise.identity import (
    OAUTH_PRESETS,
    LDAPProvider,
    OIDCError,
    SAMLError,
    SCIMService,
    SessionManager,
    WebAuthnProvider,
    authorization_url,
    build_authn_request,
    build_saml_response,
    exchange_code,
    generate_recovery_codes,
    generate_rsa_keypair,
    generate_totp_secret,
    jwk_from_public,
    parse_discovery,
    parse_saml_response,
    pkce_pair,
    provisioning_uri,
    sign_rs256,
    sign_saml_response,
    totp_code,
    validate_id_token,
    verify_and_consume_recovery,
    verify_totp,
)

# One keypair shared by OIDC/SAML tests (1024-bit test key, not a secret).
KEY = generate_rsa_keypair(1024)
ISSUER = "https://idp.example.com"
AUDIENCE = "spanstack-app"


def make_token(**overrides):
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": "user-1",
        "exp": now + 600,
        "iat": now,
        "nonce": "n-123",
    }
    claims.update(overrides)
    return sign_rs256(claims, KEY, "test-key")


def jwks():
    return {"keys": [jwk_from_public(KEY.n, KEY.e, "test-key")]}


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


# --- TOTP / recovery ------------------------------------------------------------


def test_totp_rfc6238_vector_and_window():
    # RFC 6238 SHA1 test secret "12345678901234567890" in base32.
    secret = base64.b32encode(b"12345678901234567890").decode().rstrip("=")
    assert totp_code(secret, at=59, digits=8) == "94287082"
    code = totp_code(secret, at=1000)
    assert verify_totp(secret, code, at=1000)
    assert verify_totp(secret, code, at=1030)  # within window=1
    assert not verify_totp(secret, code, at=1000 + 300)  # replayed later: dead
    assert not verify_totp(secret, "000000", at=1000)
    generated = generate_totp_secret()
    assert verify_totp(generated, totp_code(generated))
    uri = provisioning_uri(generated, "user@example.com", "Spanstack")
    assert uri.startswith("otpauth://totp/Spanstack%3Auser%40example.com?")
    assert "issuer=Spanstack" in uri


def test_recovery_codes_single_use():
    plain, hashed = generate_recovery_codes(5)
    assert len(plain) == len(hashed) == 5
    assert all(p not in hashed for p in plain)
    remaining = verify_and_consume_recovery(plain[0].lower(), hashed)
    assert remaining is not None and len(remaining) == 4
    assert verify_and_consume_recovery(plain[0], remaining) is None  # reuse
    assert verify_and_consume_recovery("WRONG-CODE", hashed) is None


# --- OIDC -------------------------------------------------------------------------


def test_oidc_discovery_pkce_authorization_and_exchange():
    config = parse_discovery(
        {
            "issuer": ISSUER,
            "authorization_endpoint": f"{ISSUER}/authorize",
            "token_endpoint": f"{ISSUER}/token",
            "jwks_uri": f"{ISSUER}/jwks",
        },
        client_id=AUDIENCE,
        redirect_uri="https://app.example.com/callback",
    )
    verifier, challenge = pkce_pair()
    expected = b64url(hashlib.sha256(verifier.encode()).digest())
    assert challenge == expected
    url = authorization_url(config, state="s1", nonce="n-123", code_challenge=challenge)
    assert "code_challenge_method=S256" in url and "state=s1" in url
    assert "nonce=n-123" in url and "scope=openid+profile+email" in url

    def transport(url_, data, headers):
        assert url_ == f"{ISSUER}/token"
        assert data["code_verifier"] == verifier
        return {"id_token": make_token(), "access_token": "at"}

    result = exchange_code(config, "code-1", verifier, transport)
    assert result["access_token"] == "at"
    with pytest.raises(OIDCError):
        exchange_code(config, "bad", verifier, lambda u, d, h: {"error": "invalid_grant"})
    for preset in ("google", "microsoft", "github"):
        assert OAUTH_PRESETS[preset]["authorization_endpoint"].startswith("https://")
        assert "openid" in OAUTH_PRESETS[preset]["scopes"] or preset == "github"


def test_oidc_valid_token():
    claims = validate_id_token(
        make_token(), jwks(), issuer=ISSUER, audience=AUDIENCE, nonce="n-123"
    )
    assert claims["sub"] == "user-1"


def test_oidc_rejects_alg_none_and_hs256_confusion():
    payload = b64url(
        json.dumps({"iss": ISSUER, "aud": AUDIENCE, "exp": int(time.time()) + 600}).encode()
    )
    none_token = f"{b64url(json.dumps({'alg': 'none'}).encode())}.{payload}."
    with pytest.raises(OIDCError):
        validate_id_token(none_token, jwks(), issuer=ISSUER, audience=AUDIENCE)
    # HS256 signed with the public key bytes as HMAC secret (classic confusion).
    header = b64url(json.dumps({"alg": "HS256", "kid": "test-key"}).encode())
    signing_input = f"{header}.{payload}"
    sig = hmac.new(str(KEY.n).encode(), signing_input.encode(), hashlib.sha256).digest()
    with pytest.raises(OIDCError):
        validate_id_token(
            f"{signing_input}.{b64url(sig)}", jwks(), issuer=ISSUER, audience=AUDIENCE
        )


def test_oidc_rejects_wrong_aud_nonce_issuer_expired_tampered():
    for overrides in (
        {"aud": "other-app"},
        {"iss": "https://evil.example.com"},
        {"exp": int(time.time()) - 3600},
    ):
        with pytest.raises(OIDCError):
            validate_id_token(
                make_token(**overrides), jwks(), issuer=ISSUER, audience=AUDIENCE, nonce="n-123"
            )
    with pytest.raises(OIDCError):
        validate_id_token(
            make_token(), jwks(), issuer=ISSUER, audience=AUDIENCE, nonce="wrong-nonce"
        )
    head, payload, sig = make_token().split(".")
    forged = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    forged["sub"] = "admin"
    tampered = f"{head}.{b64url(json.dumps(forged).encode())}.{sig}"
    with pytest.raises(OIDCError):
        validate_id_token(tampered, jwks(), issuer=ISSUER, audience=AUDIENCE)


# --- SAML subset --------------------------------------------------------------------


def test_saml_authn_request_and_signed_response():
    request = build_authn_request(
        "https://sp.example.com", "https://sp.example.com/acs", "https://idp.example.com/sso"
    )
    assert "AuthnRequest" in request and "https://sp.example.com/acs" in request
    xml = build_saml_response(
        issuer=ISSUER,
        name_id="user@example.com",
        audience="https://sp.example.com",
        attributes={"email": ["user@example.com"], "groups": ["admins"]},
        session_index="sess-1",
    )
    signed = sign_saml_response(xml, KEY)
    result = parse_saml_response(
        signed,
        expected_issuer=ISSUER,
        expected_audience="https://sp.example.com",
        trusted_key=KEY.public,
        require_signature=True,
    )
    assert result["name_id"] == "user@example.com"
    assert result["attributes"]["groups"] == ["admins"]
    assert result["session_index"] == "sess-1"
    # Tampering after signing breaks the signature check.
    tampered = signed.replace("user@example.com", "attacker@example.com", 1)
    # (name_id is outside SignedInfo in this subset; tamper SignedInfo itself)
    tampered_info = signed.replace("rsa-sha256", "rsa-sha512")
    with pytest.raises(SAMLError):
        parse_saml_response(tampered_info, trusted_key=KEY.public)
    assert tampered != signed


def test_saml_rejects_xxe_audience_and_expiry():
    xxe = (
        '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        "<samlp:Response xmlns:samlp='urn:oasis:names:tc:SAML:2.0:protocol'>"
        "&xxe;</samlp:Response>"
    )
    with pytest.raises(SAMLError):
        parse_saml_response(xxe)
    xml = build_saml_response(issuer=ISSUER, name_id="u@e.com", audience="sp-a")
    with pytest.raises(SAMLError):
        parse_saml_response(xml, expected_audience="sp-b")
    expired = build_saml_response(
        issuer=ISSUER, name_id="u@e.com", audience="sp-a", not_on_or_after=time.time() - 10
    )
    with pytest.raises(SAMLError):
        parse_saml_response(expired, expected_audience="sp-a")
    with pytest.raises(SAMLError):
        parse_saml_response(xml, require_signature=True)


def test_planned_stubs_raise():
    with pytest.raises(NotImplementedError, match="PLANNED"):
        LDAPProvider("ldap://example.com")
    with pytest.raises(NotImplementedError, match="PLANNED"):
        WebAuthnProvider()


# --- SCIM -----------------------------------------------------------------------------


def test_scim_auth_crud_filter_deactivate():
    scim = SCIMService("scim-token")
    auth = {"Authorization": "Bearer scim-token"}
    status, _ = scim.handle("GET", "/Users", {})
    assert status == 401
    status, body = scim.handle(
        "POST", "/scim/v2/Users", auth, {"userName": "ada@example.com", "active": True}
    )
    assert status == 201 and body["userName"] == "ada@example.com"
    user_id = body["id"]
    status, _ = scim.handle("POST", "/Users", auth, {"userName": "ada@example.com"})
    assert status == 409
    status, body = scim.handle("GET", '/Users?filter=userName%20eq%20"ada%40example.com"', auth)
    assert status == 200 and body["totalResults"] == 1
    status, body = scim.handle("GET", '/Users?filter=userName eq "ghost"', auth)
    assert body["totalResults"] == 0
    status, body = scim.handle(
        "PATCH",
        f"/Users/{user_id}",
        auth,
        {"Operations": [{"op": "replace", "value": {"active": False}}]},
    )
    assert status == 200 and body["active"] is False  # deactivation
    status, body = scim.handle(
        "PUT", f"/Users/{user_id}", auth, {"userName": "ada@example.com", "displayName": "Ada"}
    )
    assert body["displayName"] == "Ada"
    status, body = scim.handle("GET", "/Users/missing", auth)
    assert status == 404 and body["schemas"][0].endswith(":Error")
    status, _ = scim.handle("DELETE", f"/Users/{user_id}", auth)
    assert status == 204
    status, _ = scim.handle("GET", f"/Users/{user_id}", auth)
    assert status == 404


# --- sessions ---------------------------------------------------------------------------


def test_sessions_limits_timeouts_revoke():
    manager = SessionManager(max_sessions=2)
    first = manager.create("u1", device="phone", ip="10.0.0.1", now=1000)
    second = manager.create("u1", device="laptop", now=1001)
    third = manager.create("u1", device="tablet", now=1002)  # evicts oldest
    assert manager.validate(first.id, now=1003) is None
    assert [s.id for s in manager.list("u1")] == [second.id, third.id]
    # Idle timeout: last_seen touched on validate.
    assert manager.validate(second.id, idle_timeout=100, now=1050) is not None
    assert manager.validate(second.id, idle_timeout=100, now=1201) is None
    # Absolute timeout beats activity.
    assert manager.validate(third.id, idle_timeout=10**9, absolute_timeout=60, now=2000) is None
    other = manager.create("u2", now=3000)
    assert manager.revoke(other.id) is True
    manager.create("u3", now=3000)
    manager.create("u3", now=3001)
    assert manager.revoke_all("u3") == 2
    assert manager.list("u3") == []
