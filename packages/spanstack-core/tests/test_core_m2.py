"""Milestone 2 core: DI lifetimes/injection, providers, profiles, context,
debug pages, maintenance mode, templates + validation integration."""

import pytest
from spanstack_core import (
    Application,
    CircularDependencyError,
    Container,
    ServiceProvider,
    SpanstackError,
    get_current_app,
    get_current_request,
)
from spanstack_http import TestClient
from spanstack_validation import Schema, String


def test_constructor_injection_and_interface_binding():
    class Mailer:
        def send(self):
            return "base"

    class SmtpMailer(Mailer):
        def send(self):
            return "smtp"

    class Notifier:
        def __init__(self, mailer: Mailer):
            self.mailer = mailer

    container = Container()
    container.bind(Mailer, SmtpMailer)
    notifier = container.resolve(Notifier)
    assert isinstance(notifier.mailer, SmtpMailer)
    assert notifier.mailer.send() == "smtp"


def test_lifetimes_singleton_transient_scoped():
    class Service:
        pass

    container = Container()
    container.singleton("single", Service)
    assert container.resolve("single") is container.resolve("single")

    container.transient("transient", Service)
    assert container.resolve("transient") is not container.resolve("transient")

    container.scoped("scoped", Service)
    with pytest.raises(SpanstackError):
        container.resolve("scoped")  # outside a scope
    with container.scope():
        first = container.resolve("scoped")
        assert container.resolve("scoped") is first
    with container.scope():
        assert container.resolve("scoped") is not first


class _CircularA:
    def __init__(self, b: "_CircularB"):
        self.b = b


class _CircularB:
    def __init__(self, a: _CircularA):
        self.a = a


def test_circular_dependency_detection():
    container = Container()
    with pytest.raises(CircularDependencyError) as excinfo:
        container.resolve(_CircularA)
    assert "_CircularA" in str(excinfo.value) and "_CircularB" in str(excinfo.value)


def test_scoped_service_per_request():
    app = Application("scoped-request")
    seen = []

    class RequestStamp:
        pass

    app.container.scoped(RequestStamp, RequestStamp)

    @app.get("/stamp")
    async def stamp(service: RequestStamp):
        again = app.container.resolve(RequestStamp)
        seen.append(service is again)
        return {"same_within_request": service is again}

    client = TestClient(app)
    assert client.get("/stamp").json() == {"same_within_request": True}
    assert client.get("/stamp").json() == {"same_within_request": True}
    assert seen == [True, True]


def test_service_provider_register_and_boot():
    events = []

    class Greeter:
        pass

    class GreeterProvider(ServiceProvider):
        def register(self, app):
            events.append("register")
            app.container.singleton(Greeter, Greeter)

        async def boot(self, app):
            events.append("boot")

    app = Application("providers")
    app.add_provider(GreeterProvider)

    @app.get("/")
    async def home(greeter: Greeter):
        return {"ok": greeter is not None}

    assert TestClient(app).get("/").json() == {"ok": True}
    assert events == ["register", "boot"]


def test_environment_profiles(monkeypatch):
    monkeypatch.delenv("SPANSTACK_ENV", raising=False)
    dev = Application("dev-app", env="development")
    assert dev.debug is True
    assert dev.env == "development"

    prod = Application("prod-app")
    assert prod.debug is False
    assert prod.env == "production"

    monkeypatch.setenv("SPANSTACK_ENV", "testing")
    testing = Application("testing-app")
    assert testing.env == "testing"


def test_debug_error_page_vs_production():
    debug_app = Application("debug-app", debug=True)

    @debug_app.get("/boom")
    async def boom():
        raise RuntimeError("kaboom-debug")

    response = TestClient(debug_app).get("/boom")
    assert response.status_code == 500
    assert "kaboom-debug" in response.text
    assert "Traceback" in response.text
    assert "text/html" in response.headers.get("content-type", "")

    prod_app = Application("prod-app", debug=False)

    @prod_app.get("/boom")
    async def boom_prod():
        raise RuntimeError("kaboom-secret")

    response = TestClient(prod_app).get("/boom")
    assert response.status_code == 500
    assert "kaboom-secret" not in response.text


def test_maintenance_mode_config_and_toggle():
    app = Application("maintenance")

    @app.get("/")
    async def home():
        return {"ok": True}

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    client = TestClient(app)
    assert client.get("/").status_code == 200
    app.enable_maintenance()
    response = client.get("/")
    assert response.status_code == 503
    assert response.headers.get("retry-after") is not None
    assert client.get("/health").status_code == 200  # bypass
    app.disable_maintenance()
    assert client.get("/").status_code == 200


def test_request_context():
    app = Application("context")
    captured = {}

    @app.get("/ctx")
    async def ctx():
        captured["app"] = get_current_app()
        captured["request"] = get_current_request()
        return {"path": captured["request"].path}

    assert TestClient(app).get("/ctx").json() == {"path": "/ctx"}
    assert captured["app"] is app
    assert get_current_request() is None  # cleared after the request


def test_template_rendering_integration():
    app = Application(
        "templated",
        templates={"home.html": "<h1>Hello {{ name }}</h1>"},
    )

    @app.get("/")
    async def home():
        return app.render_template("home.html", {"name": "<Salahuddin>"})

    response = TestClient(app).get("/")
    assert response.status_code == 200
    assert "Hello &lt;Salahuddin&gt;" in response.text  # autoescaped


def test_validation_integration_422():
    app = Application("validated")
    schema = Schema({"title": String(required=True, min_length=3)})

    @app.post("/posts")
    async def create(request):
        data = await app.validate(request, schema)
        return {"title": data["title"]}

    client = TestClient(app)
    ok = client.post("/posts", json_data={"title": "Hello"})
    assert ok.status_code == 200
    bad = client.post("/posts", json_data={"title": "Hi"})
    assert bad.status_code == 422
    body = bad.json()
    assert body["success"] is False
    assert "title" in body["errors"]
