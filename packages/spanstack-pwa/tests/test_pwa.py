# spanstack-pwa: manifest, service worker, head tags, VAPID/push helpers.
import json
import shutil
import subprocess

import pytest
from spanstack_pwa import (
    Icon,
    Manifest,
    MockPushSender,
    PushMessage,
    PushSubscription,
    ServiceWorkerConfig,
    VapidKeyPair,
    b64url_decode,
    b64url_encode,
    build_push_request,
    generate_service_worker,
    generate_vapid_keys,
    head_tags,
    install_prompt_snippet,
    manifest_json,
    offline_page,
    parse_subscription,
    register_service_worker_snippet,
    subscription_fingerprint,
    validate_manifest,
    validate_vapid_public_key,
    vapid_authorization_header,
    vapid_jwt,
    verify_signature,
)

ICONS = [
    Icon("/icons/icon-192.png", "192x192"),
    Icon("/icons/icon-512.png", "512x512", purpose="any maskable"),
]


def make_subscription(endpoint="https://push.example.com/sub/abc"):
    keys = generate_vapid_keys()
    return PushSubscription(
        endpoint=endpoint,
        p256dh=keys.public_key,
        auth=b64url_encode(b"0123456789abcdef"),
    )


# -- manifest --------------------------------------------------------------- #


def test_manifest_defaults_and_json_roundtrip():
    manifest = Manifest(name="Spanstack Tasks", short_name="Tasks", icons=ICONS)
    data = json.loads(manifest.to_json())
    assert data["name"] == "Spanstack Tasks"
    assert data["short_name"] == "Tasks"
    assert data["display"] == "standalone"
    assert data["theme_color"] == "#6366f1"
    assert data["background_color"] == "#101426"
    assert data["icons"][1]["purpose"] == "any maskable"
    assert manifest.installable is True
    assert manifest.warnings() == []


def test_manifest_json_shortcut():
    data = json.loads(manifest_json(name="App", short_name="App", icons=ICONS, lang="ps-AF"))
    assert data["lang"] == "ps-AF"
    assert data["start_url"] == "/"


def test_manifest_validation_errors():
    with pytest.raises(ValueError):
        Manifest(name="  ")
    with pytest.raises(ValueError):
        Manifest(name="App", display="windowed")
    with pytest.raises(ValueError):
        Manifest(name="App", theme_color="indigo")
    with pytest.raises(ValueError):
        Manifest(name="App", start_url="javascript:alert(1)")
    with pytest.raises(ValueError):
        Manifest(name="App", start_url="/other/", scope="/app/")
    with pytest.raises(ValueError):
        Manifest(name="App", orientation="sideways")
    with pytest.raises(ValueError):
        Manifest(name="App", lang="not a tag!")


def test_icon_validation():
    assert Icon("/i.png", "192x192 512x512").max_dimension == 512
    assert Icon("/i.svg", "any", type="image/svg+xml").max_dimension == 0
    with pytest.raises(ValueError):
        Icon("/i.png", "big")
    with pytest.raises(ValueError):
        Icon("/i.png", "192x192", purpose="shiny")
    with pytest.raises(ValueError):
        Icon("", "192x192")


def test_manifest_warnings_for_missing_icons():
    manifest = Manifest(name="App", display="browser")
    warnings = manifest.warnings()
    assert any("192" in w for w in warnings)
    assert any("not installable" in w for w in warnings)
    assert manifest.installable is False
    small = Manifest(name="App", icons=[Icon("/i.png", "192x192")])
    assert small.installable is True
    assert any("512" in w for w in small.warnings())
    assert any("maskable" in w for w in small.warnings())


def test_validate_manifest_dict():
    good = Manifest(name="App", icons=ICONS).to_dict()
    assert validate_manifest(good) == []
    assert validate_manifest("nope") == ["manifest must be a JSON object"]
    problems = validate_manifest({"display": "huge", "theme_color": "red", "icons": [{}]})
    assert any("name" in p for p in problems)
    assert any("display" in p for p in problems)
    assert any("theme_color" in p for p in problems)
    assert any("192" in p for p in validate_manifest({"name": "App"}))


# -- service worker --------------------------------------------------------- #


def test_service_worker_strategies_and_versioned_caches():
    js = generate_service_worker(version="v3", precache_urls=("/", "/app.css"))
    assert '"v3"' in js
    assert 'CACHE_PREFIX + "-static-" + VERSION' in js
    assert '"/offline.html"' in js  # auto-added to precache
    assert "cache.addAll(PRECACHE_URLS)" in js
    assert "networkFirstPage" in js and "cacheFirst" in js
    assert "staleWhileRevalidate" in js
    assert 'request.mode === "navigate"' in js
    assert "API_PREFIXES" in js and '"/api/"' in js
    assert "self.skipWaiting()" in js
    assert "self.clients.claim()" in js
    assert 'addEventListener("push"' in js
    assert 'addEventListener("notificationclick"' in js


def test_service_worker_options_can_disable_features():
    js = generate_service_worker(
        ServiceWorkerConfig(
            skip_waiting=False,
            clients_claim=False,
            include_push_handlers=False,
            navigation_preload=True,
        )
    )
    assert "self.skipWaiting()" in js  # SKIP_WAITING message handler remains
    assert ".then(() => self.skipWaiting())" not in js
    assert "clients.claim" not in js
    assert "navigationPreload.enable" in js
    assert 'addEventListener("push"' not in js


def test_service_worker_config_validation():
    with pytest.raises(ValueError):
        ServiceWorkerConfig(version="v 1; evil()")
    with pytest.raises(ValueError):
        ServiceWorkerConfig(precache_urls=("relative/path",))
    with pytest.raises(TypeError):
        generate_service_worker(ServiceWorkerConfig(), version="v2")


def test_service_worker_is_valid_javascript(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not available")
    for config in (
        ServiceWorkerConfig(),
        ServiceWorkerConfig(skip_waiting=False, clients_claim=False),
    ):
        path = tmp_path / "sw.js"
        path.write_text(generate_service_worker(config))
        result = subprocess.run(
            [node, "--check", str(path)], capture_output=True, text=True, timeout=30
        )
        assert result.returncode == 0, result.stderr


def test_register_snippet_and_offline_page():
    snippet = register_service_worker_snippet("/sw.js", "/app/")
    assert "serviceWorker" in snippet and '"/sw.js"' in snippet and '"/app/"' in snippet
    with pytest.raises(ValueError):
        register_service_worker_snippet("https://evil.example/sw.js")
    page = offline_page(title="<script>alert(1)</script>", brand="Spanstack")
    assert page.startswith("<!DOCTYPE html>")
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page
    assert "#6366F1" in page and "#101426" in page
    assert "Space Grotesk" in page


# -- head tags / install prompt --------------------------------------------- #


def test_head_tags():
    tags = head_tags(app_name='My "App"', description="A <great> app")
    assert '<link rel="manifest" href="/manifest.webmanifest">' in tags
    assert '<meta name="theme-color" content="#6366f1">' in tags
    assert "prefers-color-scheme: dark" in tags and "#101426" in tags
    assert "apple-mobile-web-app-capable" in tags
    assert "apple-touch-icon" in tags
    assert "My &quot;App&quot;" in tags
    assert "A &lt;great&gt; app" in tags
    with pytest.raises(ValueError):
        head_tags(manifest_url="javascript:alert(1)")
    with pytest.raises(ValueError):
        head_tags(theme_color="blue")


def test_install_prompt_snippet():
    snippet = install_prompt_snippet("install-btn")
    assert "beforeinstallprompt" in snippet
    assert '"install-btn"' in snippet
    assert "appinstalled" in snippet
    with pytest.raises(ValueError):
        install_prompt_snippet('x");alert(1);//')


# -- VAPID keys / JWT -------------------------------------------------------- #


def test_vapid_key_generation_and_validation():
    keys = generate_vapid_keys()
    assert len(b64url_decode(keys.public_key)) == 65
    assert b64url_decode(keys.public_key)[0] == 0x04
    assert len(b64url_decode(keys.private_key)) == 32
    assert keys.application_server_key == keys.public_key
    assert validate_vapid_public_key(keys.public_key) is True
    assert validate_vapid_public_key("not-a-key") is False
    # A 65-byte point that is not on the curve must be rejected.
    bogus = b64url_encode(b"\x04" + b"\x01" * 64)
    assert validate_vapid_public_key(bogus) is False
    # Round-trip from the private key reproduces the same public key.
    restored = VapidKeyPair.from_private_b64url(keys.private_key)
    assert restored.public_key == keys.public_key


def test_vapid_pem_encodings():
    keys = generate_vapid_keys()
    assert keys.private_pem().startswith("-----BEGIN EC PRIVATE KEY-----")
    assert keys.public_pem().startswith("-----BEGIN PUBLIC KEY-----")
    # DER inside the PEM contains the raw keys.
    import base64

    private_der = base64.b64decode("".join(keys.private_pem().splitlines()[1:-1]))
    public_der = base64.b64decode("".join(keys.public_pem().splitlines()[1:-1]))
    assert keys.private_bytes in private_der
    assert keys.public_bytes in public_der


def test_ecdsa_sign_and_verify():
    keys = generate_vapid_keys()
    signature = keys.sign(b"hello spanstack")
    assert len(signature) == 64
    assert verify_signature(keys.public_key, b"hello spanstack", signature) is True
    assert verify_signature(keys.public_key, b"tampered", signature) is False
    other = generate_vapid_keys()
    assert verify_signature(other.public_key, b"hello spanstack", signature) is False
    assert verify_signature(keys.public_key, b"hello spanstack", b"short") is False


def test_vapid_jwt_claims_and_signature():
    keys = generate_vapid_keys()
    token = vapid_jwt(
        "https://push.example.com/sub/abc", "mailto:ops@example.com", keys, now=1_700_000_000
    )
    header_b64, claims_b64, signature_b64 = token.split(".")
    header = json.loads(b64url_decode(header_b64))
    claims = json.loads(b64url_decode(claims_b64))
    assert header == {"typ": "JWT", "alg": "ES256"}
    assert claims["aud"] == "https://push.example.com"
    assert claims["sub"] == "mailto:ops@example.com"
    assert claims["exp"] == 1_700_000_000 + 12 * 3600
    signing_input = f"{header_b64}.{claims_b64}".encode()
    assert verify_signature(keys.public_key, signing_input, b64url_decode(signature_b64))
    header_value = vapid_authorization_header(
        "https://push.example.com/x", "https://example.com/contact", keys, now=1_700_000_000
    )
    assert header_value.startswith("vapid t=")
    assert header_value.endswith(f", k={keys.public_key}")
    with pytest.raises(ValueError):
        vapid_jwt("https://push.example.com", "ops@example.com", keys)
    with pytest.raises(ValueError):
        vapid_jwt("https://push.example.com", "mailto:a@b.c", keys, expires_in=48 * 3600)


# -- subscriptions / messages / sender --------------------------------------- #


def test_parse_subscription_roundtrip():
    subscription = make_subscription()
    parsed = parse_subscription(json.dumps(subscription.to_dict()))
    assert parsed == subscription
    assert len(parsed.auth_bytes) == 16
    assert subscription_fingerprint(parsed) == subscription_fingerprint(subscription)
    assert len(subscription_fingerprint(parsed)) == 16


def test_parse_subscription_validation():
    keys = generate_vapid_keys()
    good_keys = {"p256dh": keys.public_key, "auth": b64url_encode(b"0123456789abcdef")}
    with pytest.raises(ValueError):
        parse_subscription({"endpoint": "http://push.example.com/x", "keys": good_keys})
    with pytest.raises(ValueError):
        parse_subscription({"endpoint": "https://push.example.com/x", "keys": {"p256dh": "x"}})
    with pytest.raises(ValueError):
        parse_subscription("not json")
    with pytest.raises(ValueError):  # auth too short
        parse_subscription(
            {
                "endpoint": "https://push.example.com/x",
                "keys": {"p256dh": keys.public_key, "auth": b64url_encode(b"short")},
            }
        )
    localhost = parse_subscription({"endpoint": "http://localhost:8000/push", "keys": good_keys})
    assert localhost.endpoint.startswith("http://localhost")


def test_push_message_payload_and_limits():
    message = PushMessage(title="Hi", body="There", url="/inbox", tag="inbox", ttl=60)
    payload = json.loads(message.payload_bytes())
    assert payload == {"title": "Hi", "body": "There", "url": "/inbox", "tag": "inbox"}
    with pytest.raises(ValueError):
        PushMessage(title="")
    with pytest.raises(ValueError):
        PushMessage(title="Hi", urgency="urgent!!")
    with pytest.raises(ValueError):
        PushMessage(title="Hi", body="x" * 5000)


def test_mock_sender_and_build_request():
    subscription = make_subscription()
    gone = make_subscription("https://push.example.com/sub/gone")
    sender = MockPushSender()
    sender.fail_with(gone.endpoint, 410)
    message = PushMessage(title="Hello")
    results = sender.send_many([subscription, gone], message)
    assert [r.status for r in results] == [201, 410]
    assert results[0].ok and not results[0].expired
    assert results[1].expired and not results[1].ok
    assert len(sender.sent) == 2

    keys = generate_vapid_keys()
    request = build_push_request(
        subscription, message, subject="mailto:ops@example.com", key_pair=keys, now=1_700_000_000
    )
    assert request["method"] == "POST"
    assert request["url"] == subscription.endpoint
    assert request["headers"]["Authorization"].startswith("vapid t=")
    assert request["headers"]["TTL"] == "86400"
    assert request["payload_encrypted"] is False  # RFC 8291 encryption is the sender's job
    assert json.loads(request["payload"])["title"] == "Hello"
