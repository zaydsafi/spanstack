import pytest
from spanstack_core import Application
from spanstack_http import TestClient
from spanstack_routing import Router


@pytest.fixture()
def client():
    app = Application("routing-test")

    @app.get("/")
    async def home():
        return {"message": "Welcome to Spanstack"}

    @app.get("/users/{id}")
    async def show_user(id: int):
        return {"user_id": id, "type": type(id).__name__}

    @app.get("/posts/{slug:slug}", name="post-detail")
    async def post(slug: str):
        return {"slug": slug}

    @app.post("/items")
    async def create_item():
        return {"created": True}

    @app.get("/files/{path:path}")
    async def files(path: str):
        return {"path": path}

    return TestClient(app), app


def test_home_route(client):
    http, _ = client
    response = http.get("/")
    assert response.status_code == 200
    assert response.json() == {"message": "Welcome to Spanstack"}


def test_dynamic_param_annotation_conversion(client):
    http, _ = client
    response = http.get("/users/42")
    assert response.json() == {"user_id": 42, "type": "int"}
    assert http.get("/users/not-a-number").status_code == 404


def test_slug_and_path_converters(client):
    http, _ = client
    assert http.get("/posts/hello-spanstack_1").json() == {"slug": "hello-spanstack_1"}
    assert http.get("/files/a/b/c.txt").json() == {"path": "a/b/c.txt"}


def test_missing_route_404(client):
    http, _ = client
    response = http.get("/nope")
    assert response.status_code == 404
    assert response.json()["success"] is False


def test_method_not_allowed_405(client):
    http, _ = client
    response = http.delete("/items")
    assert response.status_code == 405
    assert "POST" in response.headers.get("allow", "")


def test_named_route_url_generation(client):
    _, app = client
    assert app.url_for("post-detail", slug="hello") == "/posts/hello"
    with pytest.raises(KeyError):
        app.url_for("missing-route")


def test_route_listing(client):
    _, app = client
    paths = {route["path"] for route in app.list_routes()}
    assert {"/", "/users/{id}", "/posts/{slug:slug}", "/items", "/files/{path:path}"} <= paths


def test_invalid_route_rejected():
    router = Router()
    with pytest.raises(ValueError):
        router.add_route("no-leading-slash", lambda: None)
    with pytest.raises(ValueError):
        router.add_route("/x/{id:bogus}", lambda id: None)


def test_router_prefix_and_include():
    api = Router(prefix="/api")

    @api.get("/ping")
    async def ping():
        return {"pong": True}

    main = Router()
    main.include(api, prefix="/v1")
    assert main.list_routes()[0]["path"] == "/v1/api/ping"
