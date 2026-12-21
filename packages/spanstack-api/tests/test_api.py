import asyncio
import json
import logging

import pytest
from spanstack_api import (
    ApiVersionMiddleware,
    HealthRegistry,
    IdempotencyMiddleware,
    InMemoryIdempotencyStore,
    RequestIdMiddleware,
    current_request_id,
    mount_health,
)


def run(app, method="GET", path="/", *, headers=None, body=b""):
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()],
    }
    sent = []
    delivered = False

    async def receive():
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    resp_headers = {
        k.decode(): v.decode()
        for m in sent
        if m["type"] == "http.response.start"
        for k, v in m.get("headers", [])
    }
    resp_body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return status, resp_headers, resp_body, scope


def echo_app(calls):
    async def app(scope, receive, send):
        calls.append(scope)
        body = b""
        while True:
            message = await receive()
            body += message.get("body", b"")
            if not message.get("more_body", False):
                break
        payload = json.dumps(
            {"path": scope["path"], "version": scope.get("api_version"), "echo": body.decode()}
        ).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 201,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": payload})

    return app


# -- ApiVersionMiddleware ----------------------------------------------------


def test_version_from_url_prefix_strips_and_sets_state():
    calls = []
    app = ApiVersionMiddleware(echo_app(calls), ("v1", "v2"))
    status, headers, body, _scope = run(app, path="/v2/users")
    assert status == 201
    assert headers["x-api-version"] == "v2"
    assert json.loads(body) == {"path": "/users", "version": "v2", "echo": ""}
    assert calls[0]["state"]["api_version"] == "v2"
    assert calls[0]["api_version_original_path"] == "/v2/users"


def test_version_from_accept_header_vendor_and_param():
    app = ApiVersionMiddleware(echo_app([]), ("v1", "v2"))
    _s, headers, body, _ = run(
        app, path="/users", headers={"accept": "application/vnd.spanstack.v2+json"}
    )
    assert headers["x-api-version"] == "v2"
    assert json.loads(body)["path"] == "/users"
    _s, headers, _b, _ = run(app, path="/users", headers={"accept": "application/json; version=1"})
    assert headers["x-api-version"] == "v1"


def test_unsupported_version_is_406_and_app_not_called():
    calls = []
    app = ApiVersionMiddleware(echo_app(calls), ("v1",))
    status, _h, body, _ = run(app, path="/v9/users")
    assert status == 406
    assert json.loads(body)["error"] == "unsupported_api_version"
    assert json.loads(body)["supported_versions"] == ["v1"]
    status, _h, _b, _ = run(app, headers={"accept": "application/vnd.x.v3+json"})
    assert status == 406
    assert calls == []


def test_url_accept_conflict_is_406():
    app = ApiVersionMiddleware(echo_app([]), ("v1", "v2"))
    status, _h, body, _ = run(
        app, path="/v1/users", headers={"accept": "application/vnd.spanstack.v2+json"}
    )
    assert status == 406
    assert json.loads(body)["error"] == "api_version_conflict"


def test_default_version_and_unversioned_passthrough():
    with_default = ApiVersionMiddleware(echo_app([]), ("v1", "v2"), default_version=1)
    _s, headers, body, _ = run(with_default, path="/users")
    assert headers["x-api-version"] == "v1"
    assert json.loads(body)["version"] == "v1"

    bare = ApiVersionMiddleware(echo_app([]), ("v1",))
    _s, headers, body, _ = run(bare, path="/users")
    assert "x-api-version" not in headers
    assert json.loads(body)["version"] is None
    with pytest.raises(ValueError):
        ApiVersionMiddleware(echo_app([]), ("v1",), default_version="v2")


# -- IdempotencyMiddleware ---------------------------------------------------


def test_idempotent_replay_same_key_same_body():
    calls = []
    app = IdempotencyMiddleware(echo_app(calls))
    headers = {"idempotency-key": "abc-123"}
    first = run(app, "POST", "/orders", headers=headers, body=b'{"item": 1}')
    second = run(app, "POST", "/orders", headers=headers, body=b'{"item": 1}')
    assert len(calls) == 1  # app ran once
    assert first[0] == second[0] == 201
    assert first[2] == second[2]
    assert second[1]["idempotency-replayed"] == "true"
    assert "idempotency-replayed" not in first[1]


def test_idempotency_key_reuse_different_body_is_409():
    calls = []
    app = IdempotencyMiddleware(echo_app(calls))
    headers = {"idempotency-key": "abc-123"}
    run(app, "POST", "/orders", headers=headers, body=b"one")
    status, _h, body, _ = run(app, "POST", "/orders", headers=headers, body=b"two")
    assert status == 409
    assert json.loads(body)["error"] == "idempotency_key_reuse"
    assert len(calls) == 1
    # Same key on a different path is a different record.
    status, _h, _b, _ = run(app, "POST", "/other", headers=headers, body=b"two")
    assert status == 201


def test_idempotency_passthrough_without_key_or_safe_method():
    calls = []
    app = IdempotencyMiddleware(echo_app(calls))
    run(app, "POST", "/orders", body=b"x")
    run(app, "POST", "/orders", body=b"x")
    run(app, "GET", "/orders", headers={"idempotency-key": "k"})
    run(app, "GET", "/orders", headers={"idempotency-key": "k"})
    assert len(calls) == 4


def test_idempotency_ttl_expiry_and_pluggable_store():
    now = [1000.0]
    store = InMemoryIdempotencyStore(clock=lambda: now[0])
    calls = []
    app = IdempotencyMiddleware(echo_app(calls), store, ttl=60)
    headers = {"idempotency-key": "k"}
    run(app, "PUT", "/things/1", headers=headers, body=b"a")
    run(app, "PUT", "/things/1", headers=headers, body=b"a")
    assert len(calls) == 1
    now[0] += 61  # past TTL: the request executes again
    run(app, "PUT", "/things/1", headers=headers, body=b"a")
    assert len(calls) == 2


def test_idempotency_5xx_not_stored():
    calls = []

    async def flaky(scope, receive, send):
        calls.append(1)
        await receive()
        status = 500 if len(calls) == 1 else 200
        await send({"type": "http.response.start", "status": status, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    app = IdempotencyMiddleware(flaky)
    headers = {"idempotency-key": "k"}
    assert run(app, "POST", "/x", headers=headers, body=b"a")[0] == 500
    assert run(app, "POST", "/x", headers=headers, body=b"a")[0] == 200
    assert run(app, "POST", "/x", headers=headers, body=b"a")[0] == 200
    assert len(calls) == 2  # third was a replay of the stored 200


# -- RequestIdMiddleware -----------------------------------------------------


def test_request_id_generated_propagated_and_contextvar():
    seen = {}

    async def app(scope, receive, send):
        seen["contextvar"] = current_request_id()
        seen["scope"] = scope["request_id"]
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    wrapped = RequestIdMiddleware(app, access_log=False)
    _s, headers, _b, _ = run(wrapped, headers={"x-request-id": "req-42"})
    assert headers["x-request-id"] == "req-42"
    assert seen == {"contextvar": "req-42", "scope": "req-42"}
    assert current_request_id() is None  # reset after the request

    _s, headers, _b, _ = run(wrapped)  # generated UUID
    assert len(headers["x-request-id"]) == 36
    _s, headers, _b, _ = run(wrapped, headers={"x-request-id": "bad id with spaces!"})
    assert headers["x-request-id"] != "bad id with spaces!"


def test_request_id_structured_json_access_log(caplog):
    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    logger = logging.getLogger("test.access")
    wrapped = RequestIdMiddleware(app, logger=logger)
    with caplog.at_level(logging.INFO, logger="test.access"):
        run(wrapped, "GET", "/users", headers={"x-request-id": "req-1"})
    record = json.loads(caplog.records[-1].message)
    assert record["event"] == "http_access"
    assert record["request_id"] == "req-1"
    assert record["method"] == "GET"
    assert record["path"] == "/users"
    assert record["status"] == 200
    assert record["duration_ms"] >= 0


def test_request_id_logs_500_and_reraises(caplog):
    async def boom(scope, receive, send):
        raise RuntimeError("kaboom")

    wrapped = RequestIdMiddleware(boom, logger=logging.getLogger("test.access2"))
    with caplog.at_level(logging.INFO, logger="test.access2"), pytest.raises(RuntimeError):
        run(wrapped)
    assert json.loads(caplog.records[-1].message)["status"] == 500
    assert current_request_id() is None


# -- Health probes -----------------------------------------------------------


def test_health_live_and_ready_ok():
    registry = HealthRegistry()
    registry.register("database", lambda: (True, "ping 1ms"))

    @registry.check("queue")
    async def queue_check():
        return {"status": "ok", "detail": "connected"}

    app = mount_health(echo_app([]), registry)
    status, _h, body, _ = run(app, path="/health/live")
    assert status == 200
    assert json.loads(body) == {"status": "ok", "checks": {}}
    status, headers, body, _ = run(app, path="/health/ready")
    assert status == 200
    payload = json.loads(body)
    assert payload["checks"]["database"] == {"status": "ok", "detail": "ping 1ms"}
    assert payload["checks"]["queue"]["status"] == "ok"
    assert headers["cache-control"] == "no-store"


def test_health_ready_failure_is_503_live_unaffected():
    registry = HealthRegistry()

    def broken():
        raise ConnectionError("db down")

    registry.register("database", broken)
    registry.register("cache", lambda: False)
    app = mount_health(echo_app([]), registry)
    status, _h, body, _ = run(app, path="/health/ready")
    assert status == 503
    payload = json.loads(body)
    assert payload["status"] == "error"
    assert "db down" in payload["checks"]["database"]["detail"]
    assert payload["checks"]["cache"]["status"] == "error"
    # Readiness failures do not fail liveness.
    assert run(app, path="/health/live")[0] == 200


def test_health_delegates_other_paths_and_head():
    calls = []
    registry = HealthRegistry()
    registry.register("process", lambda: True, kind="live")
    app = mount_health(echo_app(calls), registry)
    status, _h, body, _ = run(app, path="/users")
    assert status == 201
    assert len(calls) == 1
    status, headers, body, _ = run(app, "HEAD", "/health/live")
    assert status == 200
    assert body == b""
    assert int(headers["content-length"]) > 0
    with pytest.raises(ValueError):
        registry.register("process", lambda: True)  # duplicate
    with pytest.raises(ValueError):
        registry.register("x", lambda: True, kind="bogus")
