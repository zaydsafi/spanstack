import gzip
import logging
import time

import pytest
from spanstack_http import (
    CORSMiddleware,
    CSRFMiddleware,
    GZipMiddleware,
    JSONResponse,
    MaintenanceModeMiddleware,
    RateLimitMiddleware,
    Request,
    RequestLoggingMiddleware,
    SecurityHeadersMiddleware,
    SessionMiddleware,
    TestClient,
    TextResponse,
    get_csrf_token,
    load_session,
    sign_session,
)


def simple_app(body="ok", status=200):
    async def app(scope, receive, send):
        await TextResponse(body, status_code=status)(scope, receive, send)

    return app


def test_cors_preflight_and_actual():
    client = TestClient(
        CORSMiddleware(simple_app(), allow_origins=["https://app.example"], max_age=3600)
    )
    preflight = client.options(
        "/items",
        headers={
            "origin": "https://app.example",
            "access-control-request-method": "POST",
            "access-control-request-headers": "content-type",
        },
    )
    assert preflight.status_code == 204
    assert preflight.headers.get("access-control-allow-origin") == "https://app.example"
    assert "POST" in preflight.headers.get("access-control-allow-methods")
    assert preflight.headers.get("access-control-max-age") == "3600"

    actual = client.get("/items", headers={"origin": "https://app.example"})
    assert actual.status_code == 200
    assert actual.headers.get("access-control-allow-origin") == "https://app.example"
    assert "Origin" in actual.headers.get("vary")

    disallowed = client.get("/items", headers={"origin": "https://evil.example"})
    assert disallowed.headers.get("access-control-allow-origin") is None


def test_cors_credentials_echoes_origin_not_star():
    client = TestClient(CORSMiddleware(simple_app(), allow_credentials=True))
    response = client.get("/", headers={"origin": "https://app.example"})
    assert response.headers.get("access-control-allow-origin") == "https://app.example"
    assert response.headers.get("access-control-allow-credentials") == "true"
    plain = TestClient(CORSMiddleware(simple_app()))
    assert (
        plain.get("/", headers={"origin": "https://x.example"}).headers.get(
            "access-control-allow-origin"
        )
        == "*"
    )


def test_security_headers():
    client = TestClient(
        SecurityHeadersMiddleware(simple_app(), hsts=31536000, permissions_policy="camera=()")
    )
    response = client.get("/")
    assert response.headers.get("x-frame-options") == "DENY"
    assert response.headers.get("x-content-type-options") == "nosniff"
    assert response.headers.get("referrer-policy") == "strict-origin-when-cross-origin"
    assert "default-src 'self'" in response.headers.get("content-security-policy")
    assert "max-age=31536000" in response.headers.get("strict-transport-security")
    assert response.headers.get("permissions-policy") == "camera=()"


def test_rate_limit_429_and_headers():
    client = TestClient(RateLimitMiddleware(simple_app(), limit=2, window=60))
    first = client.get("/")
    assert first.status_code == 200
    assert first.headers.get("x-ratelimit-limit") == "2"
    assert first.headers.get("x-ratelimit-remaining") == "1"
    assert client.get("/").headers.get("x-ratelimit-remaining") == "0"
    limited = client.get("/")
    assert limited.status_code == 429
    assert int(limited.headers.get("retry-after")) >= 1
    assert limited.headers.get("x-ratelimit-remaining") == "0"
    assert limited.json()["error"]["status"] == 429


def test_rate_limit_exempt_path():
    client = TestClient(
        RateLimitMiddleware(simple_app(), limit=1, window=60, exempt_paths=["/health"])
    )
    assert client.get("/health").status_code == 200
    assert client.get("/health").status_code == 200
    assert client.get("/").status_code == 200
    assert client.get("/").status_code == 429


def test_request_logging_id_header_and_log(caplog):
    client = TestClient(RequestLoggingMiddleware(simple_app()))
    with caplog.at_level(logging.INFO, logger="spanstack.http"):
        response = client.get("/hello")
    request_id = response.headers.get("x-request-id")
    assert request_id
    assert request_id in caplog.text
    assert "GET /hello 200" in caplog.text
    propagated = client.get("/", headers={"x-request-id": "abc-123"})
    assert propagated.headers.get("x-request-id") == "abc-123"


def test_gzip_compresses_large_and_skips_small():
    big = "hello world " * 100

    async def app(scope, receive, send):
        body = big if scope["path"] == "/big" else "tiny"
        await TextResponse(body)(scope, receive, send)

    client = TestClient(GZipMiddleware(app, minimum_size=500))
    compressed = client.get("/big", headers={"accept-encoding": "gzip"})
    assert compressed.headers.get("content-encoding") == "gzip"
    assert gzip.decompress(compressed.content).decode() == big
    assert int(compressed.headers.get("content-length")) == len(compressed.content)
    small = client.get("/small", headers={"accept-encoding": "gzip"})
    assert small.headers.get("content-encoding") is None
    assert small.text == "tiny"
    no_accept = client.get("/big")
    assert no_accept.headers.get("content-encoding") is None


def session_app():
    async def app(scope, receive, send):
        request = Request(scope, receive)
        if request.path == "/login":
            request.session["user"] = "ada"
        elif request.path == "/logout":
            request.session.clear()
        await JSONResponse({"session": dict(request.session)})(scope, receive, send)

    return SessionMiddleware(app, secret="test-secret")


def test_session_roundtrip_and_cookie():
    client = TestClient(session_app())
    assert client.get("/me").json() == {"session": {}}
    login = client.get("/login")
    assert login.json() == {"session": {"user": "ada"}}
    assert "spanstack_session" in login.cookies
    assert client.get("/me").json() == {"session": {"user": "ada"}}  # persisted
    client.get("/logout")
    assert client.get("/me").json() == {"session": {}}


def test_session_tamper_and_expiry_rejected():
    token = sign_session({"user": "ada"}, "s3cret", max_age=60)
    assert load_session(token, "s3cret") == {"user": "ada"}
    payload, expiry, signature = token.split(".")
    tampered = f"{payload}.{expiry}.{'A' * len(signature)}"
    assert load_session(tampered, "s3cret") is None
    assert load_session(token, "wrong-secret") is None
    expired = sign_session({"user": "ada"}, "s3cret", max_age=10, now=time.time() - 100)
    assert load_session(expired, "s3cret") is None

    client = TestClient(session_app())
    response = client.get("/me", cookies={"spanstack_session": tampered})
    assert response.json() == {"session": {}}
    with pytest.raises(ValueError):
        SessionMiddleware(simple_app(), secret="")


def csrf_app(**kwargs):
    async def app(scope, receive, send):
        request = Request(scope, receive)
        form = await request.form() if request.method == "POST" else {}
        await JSONResponse({"ok": True, "token": get_csrf_token(request), "form": form})(
            scope, receive, send
        )

    return CSRFMiddleware(app, **kwargs)


def test_csrf_flow_header_and_form():
    client = TestClient(csrf_app(secret="csrf-secret"))
    page = client.get("/form")
    token = page.cookies.get("spanstack_csrf")
    assert token
    assert page.json()["token"] == token

    fresh = TestClient(csrf_app(secret="csrf-secret"))
    assert fresh.post("/submit", data={"a": "1"}).status_code == 403

    # Cookie persisted by the client; token sent as header.
    via_header = client.post("/submit", data={"a": "1"}, headers={"x-csrf-token": token})
    assert via_header.status_code == 200
    assert via_header.json()["form"] == {"a": "1"}

    # Token sent as form field; body must be replayed to the app intact.
    via_form = client.post("/submit", data={"a": "2", "_csrf": token})
    assert via_form.status_code == 200
    assert via_form.json()["form"] == {"a": "2", "_csrf": token}

    wrong = client.post("/submit", data={"a": "1"}, headers={"x-csrf-token": "nope"})
    assert wrong.status_code == 403


def test_csrf_exempt_path():
    client = TestClient(csrf_app(exempt_paths=["/webhook"]))
    assert client.post("/webhook", data={"a": "1"}).status_code == 200


def test_maintenance_mode_and_bypass():
    client = TestClient(MaintenanceModeMiddleware(simple_app(), retry_after=120))
    response = client.get("/")
    assert response.status_code == 503
    assert response.headers.get("retry-after") == "120"
    assert client.get("/health").status_code == 200

    off = TestClient(MaintenanceModeMiddleware(simple_app(), enabled=lambda scope: False))
    assert off.get("/").status_code == 200


async def test_non_http_scope_passes_through():
    seen = []

    async def app(scope, receive, send):
        seen.append(scope["type"])

    stack = MaintenanceModeMiddleware(CORSMiddleware(SessionMiddleware(app, secret="x")))

    async def receive():
        return {"type": "lifespan.startup"}

    async def send(message):
        raise AssertionError("should not send")

    await stack({"type": "lifespan"}, receive, send)
    assert seen == ["lifespan"]
