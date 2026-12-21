# Milestone 11 security: RBAC/ABAC, API keys, IP, ChaCha20, secrets,
# password policy/lockout, headers, webhooks, classification.
import asyncio
import json
import time

import pytest
from spanstack_enterprise.security import (
    APIKeyError,
    APIKeyManager,
    DataClassification,
    DecryptionError,
    EncryptedField,
    EnvSecrets,
    FieldEncryptor,
    FileSecrets,
    IPAllowlistMiddleware,
    LockoutTracker,
    PasswordPolicy,
    Policy,
    PolicyEngine,
    RBACEngine,
    SecretNotFoundError,
    VaultSecrets,
    build_csp,
    chacha20_block,
    chacha20_xor,
    classify_field,
    deliver_webhook,
    field_classification,
    ip_allowed,
    permission_matches,
    security_headers,
    sign_webhook,
    verify_webhook,
)


def test_permission_wildcards():
    assert permission_matches("*", "anything.at.all")
    assert permission_matches("users.*", "users.read")
    assert permission_matches("users.*", "users.read.profile")
    assert permission_matches("users.read", "users.read")
    assert not permission_matches("users.read", "users.write")
    assert not permission_matches("users.*", "groups.read")


def test_rbac_hierarchy_and_tenant_scope():
    rbac = RBACEngine()
    rbac.add_role("viewer", ["docs.read"])
    rbac.add_role("editor", ["docs.write"], parents=["viewer"])
    rbac.add_role("admin", ["*"], parents=["editor"])
    rbac.assign("ada", "editor")  # global: applies in every tenant
    rbac.assign("bob", "admin", tenant="acme")  # tenant-scoped only
    assert rbac.can("ada", "docs.read")  # inherited
    assert rbac.can("ada", "docs.write", tenant="globex")
    assert not rbac.can("ada", "docs.delete")
    assert rbac.can("bob", "anything", tenant="acme")
    assert not rbac.can("bob", "docs.read", tenant="globex")
    assert not rbac.can("bob", "docs.read")  # no global assignment
    assert rbac.revoke("ada", "editor") is True
    assert not rbac.can("ada", "docs.read")
    with pytest.raises(KeyError):
        rbac.assign("ada", "no-such-role")


def test_abac_deny_overrides_and_explain():
    engine = PolicyEngine(
        [
            Policy("editors-write", "allow", "docs.write", "document", {"subject.role": "editor"}),
            Policy("no-write-when-locked", "deny", "docs.*", "document", {"resource.locked": True}),
            Policy(
                "owner-read",
                "allow",
                "docs.read",
                "document",
                {"owner": lambda s, r: s.get("id") == r.get("owner_id")},
            ),
        ]
    )
    editor = {"id": "u1", "role": "editor"}
    doc = {"type": "document", "locked": False, "owner_id": "u2"}
    assert engine.evaluate(editor, "docs.write", doc)
    locked = {**doc, "locked": True}
    assert not engine.evaluate(editor, "docs.write", locked)  # deny overrides
    explanation = engine.explain(editor, "docs.write", locked)
    assert explanation["matched_deny"] == ["no-write-when-locked"]
    assert explanation["reason"] == "deny-overrides"
    assert engine.evaluate({"id": "u2"}, "docs.read", doc)
    assert not engine.evaluate({"id": "u3"}, "docs.read", doc)  # default deny
    assert engine.explain({"id": "u3"}, "docs.read", doc)["reason"] == "default deny"


def test_api_key_lifecycle_scope_expiry_ip_rotation():
    manager = APIKeyManager()
    plaintext, record = manager.create(
        "ci",
        ["deploys.*"],
        tenant="acme",
        expires_at=time.time() + 3600,
        ip_allowlist=["10.0.0.0/8"],
    )
    assert plaintext.startswith("nxk_")
    assert "secret" not in json.dumps(record)
    verified = manager.verify(plaintext, required_scope="deploys.run", ip="10.1.2.3")
    assert verified["id"] == record["id"] and verified["last_used_at"] is not None
    with pytest.raises(APIKeyError):
        manager.verify(plaintext, required_scope="users.delete", ip="10.1.2.3")
    with pytest.raises(APIKeyError):
        manager.verify(plaintext, ip="192.168.1.1")
    with pytest.raises(APIKeyError):
        manager.verify(plaintext, ip="10.1.2.3", now=time.time() + 7200)  # expired
    with pytest.raises(APIKeyError):
        manager.verify(plaintext + "x", ip="10.1.2.3")
    with pytest.raises(APIKeyError):
        manager.verify("not-a-key")
    new_plaintext, new_record = manager.rotate(record["id"])
    assert new_record["id"] != record["id"]
    with pytest.raises(APIKeyError):
        manager.verify(plaintext, ip="10.1.2.3")  # old revoked by rotation
    assert manager.verify(new_plaintext, ip="10.1.2.3")["tenant"] == "acme"
    assert all("secret_hash" not in r for r in manager.list())
    assert manager.revoke(new_record["id"]) is True
    with pytest.raises(APIKeyError):
        manager.verify(new_plaintext, ip="10.1.2.3")


def test_ip_allowed_and_middleware():
    assert ip_allowed("10.1.2.3", ["10.0.0.0/8"])
    assert ip_allowed("203.0.113.7", ["203.0.113.7"])
    assert not ip_allowed("10.1.2.3", ["192.168.0.0/16"])
    assert not ip_allowed("not-an-ip", ["0.0.0.0/0"])

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    def run(middleware, ip):
        sent = []

        async def receive():
            return {"type": "http.request"}

        async def send(message):
            sent.append(message)

        scope = {"type": "http", "path": "/", "client": (ip, 1234), "headers": []}
        asyncio.run(middleware(scope, receive, send))
        return sent[0]["status"]

    wrapped = IPAllowlistMiddleware(app, allow=["10.0.0.0/8"], deny=["10.9.0.0/16"])
    assert run(wrapped, "10.1.1.1") == 200
    assert run(wrapped, "10.9.1.1") == 403  # deny wins
    assert run(wrapped, "8.8.8.8") == 403


def test_chacha20_rfc8439_vector():
    key = bytes(range(32))
    nonce = bytes.fromhex("000000090000004a00000000")
    block = chacha20_block(key, nonce, 1)
    assert block.hex() == (
        "10f1e7e4d13b5915500fdd1fa32071c4c7d1f4c733c068030422aa9ac3d46c4e"
        "d2826446079faa0914c2d705d98b02a2b5129cd1de164eb9cbd083e8a2503c4e"
    )
    # RFC 8439 section 2.4.2 encryption example (different nonce).
    nonce = bytes.fromhex("000000000000004a00000000")
    plaintext = b"Ladies and Gentlemen of the class of '99: If I could offer you only one tip"
    ciphertext = chacha20_xor(key, nonce, plaintext)
    assert ciphertext[:16].hex() == "6e2e359a2568f98041ba0728dd0d6981"
    assert chacha20_xor(key, nonce, ciphertext) == plaintext


def test_field_encryption_roundtrip_tamper_rotation():
    encryptor = FieldEncryptor({1: b"a" * 32, 2: b"b" * 32}, current_version=1)
    token = encryptor.encrypt("sensitive-value")
    assert token.startswith("nxe1.1.")
    assert "sensitive" not in token
    assert encryptor.decrypt(token) == "sensitive-value"
    assert encryptor.encrypt("sensitive-value") != token  # random nonce
    parts = token.split(".")
    flipped = "A" if parts[3][0] != "A" else "B"
    tampered = ".".join([*parts[:3], flipped + parts[3][1:], parts[4]])
    with pytest.raises(DecryptionError):
        encryptor.decrypt(tampered)
    with pytest.raises(DecryptionError):
        encryptor.decrypt("nxe1.99." + ".".join(parts[2:]))
    rotated_encryptor = FieldEncryptor({1: b"a" * 32, 2: b"b" * 32}, current_version=2)
    rotated = rotated_encryptor.rotate_token(token)
    assert rotated.startswith("nxe1.2.")
    assert rotated_encryptor.decrypt(rotated) == "sensitive-value"
    with pytest.raises(ValueError):
        FieldEncryptor({1: b"short"}, current_version=1)

    field = EncryptedField(encryptor, "ssn")
    row = {}
    field.set(row, "123-45-6789")
    assert row["ssn"] != "123-45-6789"
    assert field.get(row) == "123-45-6789"
    field.set(row, None)
    assert field.get(row) is None


def test_secrets_providers(tmp_path):
    env = EnvSecrets(prefix="NX_", environ={"NX_API_KEY": "from-env"})
    assert env.get("API_KEY") == "from-env"
    with pytest.raises(SecretNotFoundError):
        env.get("MISSING")
    assert env.get("MISSING", "fallback") == "fallback"

    path = tmp_path / "secrets.json"
    path.write_text(json.dumps({"db_password": "from-file"}))
    assert FileSecrets(path).get("db_password") == "from-file"

    def transport(method, url, headers):
        assert headers["X-Vault-Token"] == "vault-token"
        assert url == "https://vault.example.com/v1/secret/data/app/db"
        return {"data": {"data": {"value": "from-vault"}}}

    vault = VaultSecrets("https://vault.example.com", "vault-token", transport)
    assert vault.get("app/db") == "from-vault"


def test_password_policy_and_lockout():
    policy = PasswordPolicy(
        min_length=10,
        require_symbol=True,
        history_hashes=[PasswordPolicy.hash_for_history("OldPassword1!")],
        breach_checker=lambda pw: pw == "Breached1!xx",
    )
    assert policy.validate("Str0ng!Pass") == []
    errors = policy.validate("weak")
    assert any("at least 10" in e for e in errors)
    assert any("uppercase" in e for e in errors)
    assert any("digit" in e for e in errors)
    assert any("symbol" in e for e in errors)
    assert any("reuse" in e for e in policy.validate("OldPassword1!"))
    assert any("breach" in e for e in policy.validate("Breached1!xx"))
    assert policy.check_history("OldPassword1!")

    clock = {"now": 1000.0}
    anomalies = []
    tracker = LockoutTracker(
        max_attempts=3,
        lockout_seconds=60,
        clock=lambda: clock["now"],
        on_anomaly=lambda acct, n: anomalies.append((acct, n)),
    )
    assert tracker.record_failure("ada") is False
    assert tracker.record_failure("ada") is False
    assert tracker.record_failure("ada") is True
    assert tracker.is_locked("ada")
    assert anomalies == [("ada", 3)]
    clock["now"] += 61
    assert not tracker.is_locked("ada")
    tracker.record_failure("ada")
    tracker.record_success("ada")
    assert tracker.failures("ada") == 0


def test_csp_and_security_headers():
    csp = build_csp({"default-src": ["'self'"], "img-src": "'self' data:"})
    assert csp == "default-src 'self'; img-src 'self' data:"
    headers = security_headers()
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["X-Frame-Options"] == "DENY"
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    assert security_headers(csp)["Content-Security-Policy"] == csp


def test_webhook_sign_verify_replay_and_delivery():
    payload = b'{"event":"ping"}'
    header = sign_webhook("whsec_test", payload, timestamp=1000)
    assert verify_webhook("whsec_test", payload, header, now=1100)
    assert not verify_webhook("whsec_test", b'{"event":"pong"}', header, now=1100)
    assert not verify_webhook("wrong-secret", payload, header, now=1100)
    assert not verify_webhook("whsec_test", payload, header, now=1000 + 301)  # replay
    assert not verify_webhook("whsec_test", payload, "garbage", now=1100)

    attempts = {"n": 0}
    sleeps = []

    def flaky(url, body, headers):
        attempts["n"] += 1
        assert verify_webhook("whsec_test", body, headers["X-Spanstack-Signature"], now=2000)
        return 500 if attempts["n"] < 3 else 200

    result = deliver_webhook(
        "https://example.com/hook",
        payload,
        "whsec_test",
        flaky,
        retries=3,
        sleep=sleeps.append,
        now=lambda: 2000.0,
    )
    assert result == {"delivered": True, "attempts": 3, "status": 200}
    assert sleeps == [1.0, 2.0]

    queue = []
    result = deliver_webhook(
        "https://example.com/hook",
        payload,
        "whsec_test",
        lambda u, b, h: 503,
        retries=1,
        queue=queue,
        sleep=lambda s: None,
        now=lambda: 2000.0,
    )
    assert result["delivered"] is False and len(queue) == 1


def test_data_classification():
    classify_field("ssn", DataClassification.RESTRICTED)
    assert field_classification("ssn") is DataClassification.RESTRICTED
    assert field_classification("unclassified") is DataClassification.INTERNAL
