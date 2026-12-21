import pytest
from spanstack_core import Application, Config, ConfigurationError, Container, SpanstackError
from spanstack_http import HTTPException, JSONResponse, TestClient


def test_config_env_override(monkeypatch):
    config = Config({"PORT": 8000, "DEBUG": False})
    assert config.get("port") == 8000
    monkeypatch.setenv("SPANSTACK_PORT", "9000")
    monkeypatch.setenv("SPANSTACK_DEBUG", "true")
    assert config.get("PORT") == 9000
    assert config.get("DEBUG") is True
    with pytest.raises(ConfigurationError):
        config.require("MISSING_KEY")


def test_config_env_file(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("# comment\nAPP_NAME=demo\nWORKERS=4\n")
    config = Config()
    assert config.load_env_file(env_file) == 2
    assert config.get("APP_NAME") == "demo"
    assert config.get("WORKERS") == 4


def test_container_instance_factory_singleton():
    container = Container()
    container.register("name", "spanstack")
    assert container.resolve("name") == "spanstack"

    calls = []
    container.factory("counter", lambda c: calls.append(1) or len(calls))
    assert container.resolve("counter") == 1
    assert container.resolve("counter") == 2

    container.singleton("cache", lambda c: object())
    assert container.resolve("cache") is container.resolve("cache")

    with pytest.raises(SpanstackError):
        container.resolve("missing")


def test_lifecycle_and_middleware():
    events = []
    app = Application("lifecycle")

    @app.on_startup
    async def startup():
        events.append("startup")

    @app.on_shutdown
    def shutdown():
        events.append("shutdown")

    class HeaderMiddleware:
        def __init__(self, inner):
            self.inner = inner

        async def __call__(self, scope, receive, send):
            async def send_with_header(message):
                if message["type"] == "http.response.start":
                    message["headers"].append((b"x-spanstack", b"1"))
                await send(message)

            await self.inner(scope, receive, send_with_header)

    app.add_middleware(HeaderMiddleware)

    @app.get("/")
    async def home():
        return {"ok": True}

    client = TestClient(app)
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers.get("x-spanstack") == "1"
    assert events == ["startup"]


@pytest.mark.asyncio
async def test_startup_shutdown_handlers():
    events = []
    app = Application("async-lifecycle")
    app.on_startup(lambda: events.append("up"))
    app.on_shutdown(lambda: events.append("down"))
    await app.startup()
    await app.startup()  # idempotent
    await app.shutdown()
    assert events == ["up", "down"]


def test_exception_handler_and_500():
    app = Application("errors")

    @app.exception_handler(HTTPException)
    async def handle_http(request, exc):
        return JSONResponse({"custom": exc.status_code}, status_code=exc.status_code)

    @app.get("/boom")
    async def boom():
        raise RuntimeError("kaboom")

    client = TestClient(app)
    missing = client.get("/missing")
    assert missing.status_code == 404
    assert missing.json() == {"custom": 404}
    failed = client.get("/boom")
    assert failed.status_code == 500
    assert "kaboom" not in failed.text  # no internals leaked when debug=False


def test_sync_handler_and_text_return():
    app = Application("sync")

    @app.get("/text")
    def text():
        return "hello"

    assert TestClient(app).get("/text").text == "hello"
