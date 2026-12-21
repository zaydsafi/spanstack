import base64
import json
import time

import pytest
from spanstack_auth import (
    AuthConfig,
    AuthConfigError,
    MemoryMailer,
    PermissionPolicy,
    Policy,
    User,
    current_user,
    decode_jwt,
    encode_jwt,
    get_or_create_role,
    hash_password,
    mount_auth,
    needs_rehash,
    verify_password,
)
from spanstack_auth.tokens import ExpiredTokenError, InvalidTokenError
from spanstack_core import Application
from spanstack_database import Database
from spanstack_http import TestClient


def make_app(**config_kwargs):
    app = Application("auth-test", env="testing")
    mailer = MemoryMailer()
    config_kwargs.setdefault("secret", "test-secret-key")
    config_kwargs.setdefault("mailer", mailer)
    auth = mount_auth(app, Database("sqlite:///:memory:"), **config_kwargs)
    return app, auth, mailer, TestClient(app)


def register(client, email="ada@example.com", password="password123", **extra):
    return client.post(
        "/api/auth/register",
        json_data={"name": "Ada", "email": email, "password": password, **extra},
    )


def bearer(token):
    return {"authorization": f"Bearer {token}"}


# -- passwords ---------------------------------------------------------------


def test_password_hashing_roundtrip_and_salt():
    encoded = hash_password("correct horse battery staple")
    assert encoded.startswith("scrypt$")
    assert verify_password("correct horse battery staple", encoded)
    assert not verify_password("wrong", encoded)
    assert hash_password("correct horse battery staple") != encoded  # per-password salt
    assert not needs_rehash(encoded)
    assert needs_rehash("pbkdf2_sha256$600000$c2FsdA$aGFzaA")
    assert not verify_password("x", "garbage")
    assert not verify_password("x", None)


def test_pbkdf2_hash_verifies():
    import hashlib

    salt = b"0123456789abcdef"
    digest = hashlib.pbkdf2_hmac("sha256", b"hunter2hunter", salt, 1000, dklen=32)
    b64 = lambda raw: base64.urlsafe_b64encode(raw).decode().rstrip("=")  # noqa: E731
    encoded = f"pbkdf2_sha256$1000${b64(salt)}${b64(digest)}"
    assert verify_password("hunter2hunter", encoded)
    assert not verify_password("nope", encoded)


# -- JWT ---------------------------------------------------------------------


def test_jwt_roundtrip_claims():
    token = encode_jwt({"sub": "7", "type": "access"}, "secret", expires_in=60)
    claims = decode_jwt(token, "secret")
    assert claims["sub"] == "7"
    assert claims["exp"] > claims["iat"]
    assert claims["nbf"] <= claims["iat"]
    assert claims["jti"]


def test_jwt_tamper_and_wrong_secret_rejected():
    token = encode_jwt({"sub": "7"}, "secret")
    header, payload, signature = token.split(".")
    forged_payload = (
        base64.urlsafe_b64encode(json.dumps({"sub": "1", "exp": int(time.time()) + 9999}).encode())
        .decode()
        .rstrip("=")
    )
    with pytest.raises(InvalidTokenError):
        decode_jwt(f"{header}.{forged_payload}.{signature}", "secret")
    with pytest.raises(InvalidTokenError):
        decode_jwt(token, "other-secret")


def test_jwt_alg_none_and_other_alg_rejected():
    payload = (
        base64.urlsafe_b64encode(json.dumps({"sub": "1", "exp": int(time.time()) + 9999}).encode())
        .decode()
        .rstrip("=")
    )
    for alg in ("none", "HS384", "RS256"):
        header = (
            base64.urlsafe_b64encode(json.dumps({"alg": alg, "typ": "JWT"}).encode())
            .decode()
            .rstrip("=")
        )
        with pytest.raises(InvalidTokenError):
            decode_jwt(f"{header}.{payload}.", "secret")


def test_jwt_expiry_and_nbf():
    expired = encode_jwt({"sub": "7"}, "secret", expires_in=-10)
    with pytest.raises(ExpiredTokenError):
        decode_jwt(expired, "secret")
    future = encode_jwt({"sub": "7"}, "secret", expires_in=3600, not_before_delay=600)
    with pytest.raises(InvalidTokenError):
        decode_jwt(future, "secret")


def test_production_requires_secret(monkeypatch):
    monkeypatch.delenv("SPANSTACK_AUTH_SECRET", raising=False)
    with pytest.raises(AuthConfigError):
        AuthConfig(env="production").resolve_secret()
    app = Application("prod", env="production")
    with pytest.raises(AuthConfigError):
        mount_auth(app, Database("sqlite:///:memory:"))
    # Development falls back to an ephemeral secret with a warning.
    with pytest.warns(UserWarning, match="ephemeral"):
        assert AuthConfig(env="development").resolve_secret()


# -- flows -------------------------------------------------------------------


def test_register_login_me_logout():
    _, _, mailer, client = make_app()
    response = register(client)
    assert response.status_code == 201
    data = response.json()["data"]
    assert data["user"]["email"] == "ada@example.com"
    assert data["user"]["roles"] == []
    assert data["user"]["email_verified"] is False
    assert data["token_type"] == "bearer"
    assert data["expires_in"] == 3600
    assert mailer.last("email_verification") is not None

    me = client.get("/api/auth/me", headers=bearer(data["access_token"]))
    assert me.status_code == 200
    assert me.json()["data"]["user"]["id"] == data["user"]["id"]
    assert client.get("/api/auth/me").status_code == 401

    bad = client.post(
        "/api/auth/login", json_data={"email": "ada@example.com", "password": "wrongwrong"}
    )
    assert bad.status_code == 401
    assert bad.json() == {
        "success": False,
        "error": {"status": 401, "message": "Invalid email or password"},
    }
    unknown = client.post(
        "/api/auth/login", json_data={"email": "nobody@example.com", "password": "whatever123"}
    )
    assert unknown.status_code == 401
    assert unknown.json()["error"]["message"] == "Invalid email or password"

    login = client.post(
        "/api/auth/login", json_data={"email": "ada@example.com", "password": "password123"}
    )
    assert login.status_code == 200
    refresh = login.json()["data"]["refresh_token"]
    logout = client.post("/api/auth/logout", json_data={"refresh_token": refresh})
    assert logout.json() == {"success": True, "data": {"logged_out": True}}
    assert client.post("/api/auth/refresh", json_data={"refresh_token": refresh}).status_code == 401


def test_register_validation_and_duplicate():
    _, _, _, client = make_app()
    invalid = client.post(
        "/api/auth/register", json_data={"name": "", "email": "nope", "password": "short"}
    )
    assert invalid.status_code == 422
    body = invalid.json()
    assert body["success"] is False
    assert set(body["errors"]) >= {"email", "password"}
    assert register(client).status_code == 201
    duplicate = register(client)
    assert duplicate.status_code == 422
    assert "email" in duplicate.json()["errors"]


def test_refresh_rotation_and_reuse_revokes_all():
    _, _, _, client = make_app()
    first = register(client).json()["data"]["refresh_token"]
    rotated = client.post("/api/auth/refresh", json_data={"refresh_token": first})
    assert rotated.status_code == 200
    second = rotated.json()["data"]["refresh_token"]
    assert second != first
    assert rotated.json()["data"]["access_token"]
    # Reusing the rotated token is treated as theft: everything revoked.
    reuse = client.post("/api/auth/refresh", json_data={"refresh_token": first})
    assert reuse.status_code == 401
    assert client.post("/api/auth/refresh", json_data={"refresh_token": second}).status_code == 401
    assert client.post("/api/auth/refresh", json_data={"refresh_token": "nope"}).status_code == 401


def test_session_cookie_login():
    _, _, _, client = make_app()
    register(client)
    login = client.post(
        "/api/auth/login",
        json_data={"email": "ada@example.com", "password": "password123", "session": True},
    )
    cookies = login.headers.get_all("set-cookie")
    assert any("spanstack_auth_session=" in c and "HttpOnly" in c for c in cookies)
    # TestClient stores the cookie; /me works without a Bearer token.
    assert client.get("/api/auth/me").status_code == 200
    client.post("/api/auth/logout", json_data={})
    assert client.get("/api/auth/me").status_code == 401


def test_forgot_and_reset_password_single_use():
    _, _, mailer, client = make_app()
    register(client)
    # No enumeration: unknown email also gets 200, and no mail.
    before = len(mailer.messages)
    unknown = client.post("/api/auth/forgot-password", json_data={"email": "ghost@example.com"})
    assert unknown.status_code == 200
    assert len(mailer.messages) == before
    known = client.post("/api/auth/forgot-password", json_data={"email": "ada@example.com"})
    assert known.status_code == 200
    assert known.json() == unknown.json()
    token = mailer.last("password_reset").token
    reset = client.post(
        "/api/auth/reset-password", json_data={"token": token, "password": "newpassword456"}
    )
    assert reset.status_code == 200
    # Single-use.
    again = client.post(
        "/api/auth/reset-password", json_data={"token": token, "password": "anotherpass789"}
    )
    assert again.status_code == 400
    assert (
        client.post(
            "/api/auth/login", json_data={"email": "ada@example.com", "password": "password123"}
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/auth/login",
            json_data={"email": "ada@example.com", "password": "newpassword456"},
        ).status_code
        == 200
    )


def test_verify_email_single_use_and_resend():
    _, _, mailer, client = make_app()
    data = register(client).json()["data"]
    token = mailer.last("email_verification").token
    verified = client.post("/api/auth/verify-email", json_data={"token": token})
    assert verified.status_code == 200
    assert verified.json()["data"]["user"]["email_verified"] is True
    assert client.post("/api/auth/verify-email", json_data={"token": token}).status_code == 400
    # GET link variant + resend (auth required).
    assert client.post("/api/auth/resend-verification", json_data={}).status_code == 401
    resend = client.post(
        "/api/auth/resend-verification", json_data={}, headers=bearer(data["access_token"])
    )
    assert resend.status_code == 200


def test_expired_action_token_rejected():
    _, auth, mailer, client = make_app(reset_token_ttl=-1)
    register(client)
    client.post("/api/auth/forgot-password", json_data={"email": "ada@example.com"})
    token = mailer.last("password_reset").token
    response = client.post(
        "/api/auth/reset-password", json_data={"token": token, "password": "newpassword456"}
    )
    assert response.status_code == 400


def test_login_rate_limit():
    _, _, _, client = make_app(login_rate_limit=3)
    register(client)
    for _ in range(3):
        client.post(
            "/api/auth/login", json_data={"email": "ada@example.com", "password": "wrongwrong"}
        )
    limited = client.post(
        "/api/auth/login", json_data={"email": "ada@example.com", "password": "password123"}
    )
    assert limited.status_code == 429


# -- API tokens + RBAC ---------------------------------------------------------


def test_api_token_lifecycle_and_abilities():
    app, auth, _, client = make_app()
    data = register(client).json()["data"]
    headers = bearer(data["access_token"])

    @app.get("/api/posts", middleware=[auth.requires_permission("posts.read")])
    async def posts(request):
        return {"ok": True}

    @app.post("/api/posts", middleware=[auth.requires_permission("posts.create")])
    async def create_post(request):
        return {"ok": True}

    user = User.find(data["user"]["id"])
    role = get_or_create_role("author")
    role.grant("posts.read")
    role.grant("posts.create")
    user.assign_role(role)

    created = client.post(
        "/api/auth/api-tokens",
        json_data={"name": "ci", "abilities": ["posts.read"]},
        headers=headers,
    )
    assert created.status_code == 201
    token = created.json()["data"]["token"]
    assert token.startswith("nx_")
    assert created.json()["data"]["api_token"]["abilities"] == ["posts.read"]

    listed = client.get("/api/auth/api-tokens", headers=headers)
    assert len(listed.json()["data"]["api_tokens"]) == 1
    assert "token" not in listed.json()["data"]["api_tokens"][0]

    # Ability posts.read allows GET, denies POST despite RBAC allowing both.
    assert client.get("/api/posts", headers=bearer(token)).status_code == 200
    assert client.post("/api/posts", json_data={}, headers=bearer(token)).status_code == 403
    # JWT auth is governed by RBAC alone.
    assert client.post("/api/posts", json_data={}, headers=headers).status_code == 200

    token_id = created.json()["data"]["api_token"]["id"]
    revoked = client.delete(f"/api/auth/api-tokens/{token_id}", headers=headers)
    assert revoked.status_code == 200
    assert client.get("/api/posts", headers=bearer(token)).status_code == 401


def test_rbac_allow_deny_and_current_user():
    app, auth, _, client = make_app()

    @app.get("/admin", middleware=[auth.requires_role("admin")])
    async def admin(request):
        return {"user": current_user(request).email}

    @app.get("/me-again", middleware=[auth.require_auth()])
    async def me_again(request):
        return {"roles": current_user(request).role_names()}

    data = register(client).json()["data"]
    headers = bearer(data["access_token"])
    assert client.get("/admin", headers=headers).status_code == 403
    assert client.get("/admin").status_code == 401
    user = User.find(data["user"]["id"])
    assert not user.has_role("admin")
    user.assign_role("admin")
    assert user.has_role("admin")
    assert client.get("/admin", headers=headers).status_code == 200
    assert client.get("/me-again", headers=headers).json() == {"roles": ["admin"]}
    # Wildcard permissions.
    role = get_or_create_role("editor")
    role.grant("posts.*")
    user.assign_role(role)
    assert user.has_permission("posts.delete")
    assert not user.has_permission("users.delete")


def test_policy_helpers():
    _, _, _, client = make_app()
    data = register(client).json()["data"]
    user = User.find(data["user"]["id"])
    with pytest.raises(Exception) as excinfo:
        Policy().authorize(user, "update")
    assert getattr(excinfo.value, "status", None) == 403
    role = get_or_create_role("author")
    role.grant("posts.update")
    user.assign_role(role)
    PermissionPolicy("posts").authorize(user, "update")  # no raise
