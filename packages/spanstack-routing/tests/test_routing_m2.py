"""Milestone 2 routing: groups, middleware, constraints, optional params,
subdomains, controllers/resources, binders, handler DI."""

import pytest
from spanstack_core import Application
from spanstack_http import JSONResponse, TestClient
from spanstack_routing import ApiController, Controller, action


def test_group_prefix_name_and_middleware():
    app = Application("groups")
    calls = []

    async def guard(request, nxt):
        calls.append("guard")
        if request.headers.get("x-key") != "secret":
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return await nxt(request)

    api = app.group("/api", middleware=[guard], name_prefix="api.")

    @api.get("/users", name="users")
    async def users():
        return {"users": []}

    client = TestClient(app)
    assert client.get("/api/users").status_code == 401
    ok = client.get("/api/users", headers={"x-key": "secret"})
    assert ok.status_code == 200
    assert app.url_for("api.users") == "/api/users"
    assert calls == ["guard", "guard"]


def test_route_middleware_ordering():
    app = Application("order")
    order = []

    def make(tag):
        async def middleware(request, nxt):
            order.append(f"{tag}-in")
            response = await nxt(request)
            order.append(f"{tag}-out")
            return response

        return middleware

    group = app.group("/g", middleware=[make("group")])

    @group.get("/x", middleware=[make("route")])
    async def x():
        order.append("handler")
        return {"ok": True}

    assert TestClient(app).get("/g/x").status_code == 200
    assert order == ["group-in", "route-in", "handler", "route-out", "group-out"]


def test_optional_parameter():
    app = Application("optional")

    @app.get("/posts/{id:int?}", name="posts")
    async def posts(id=None):
        return {"id": id}

    client = TestClient(app)
    assert client.get("/posts").json() == {"id": None}
    assert client.get("/posts/5").json() == {"id": 5}
    assert app.url_for("posts") == "/posts"
    assert app.url_for("posts", id=5) == "/posts/5"


def test_regex_constraint():
    app = Application("constraints")

    @app.get("/codes/{code}", constraints={"code": r"\d{4}"})
    async def code(code: str):
        return {"code": code}

    client = TestClient(app)
    assert client.get("/codes/1234").json() == {"code": "1234"}
    assert client.get("/codes/12").status_code == 404
    assert client.get("/codes/abcd").status_code == 404


def test_subdomain_matching_and_capture():
    app = Application("subdomains")

    @app.get("/home", subdomain="api")
    async def api_home():
        return {"area": "api"}

    @app.get("/tenant", subdomain="{tenant}")
    async def tenant_home(tenant: str):
        return {"tenant": tenant}

    @app.get("/home")
    async def web_home():
        return {"area": "web"}

    client = TestClient(app)
    assert client.get("/home", headers={"host": "api.example.com"}).json() == {"area": "api"}
    assert client.get("/home", headers={"host": "www.example.com"}).json() == {"area": "web"}
    assert client.get("/tenant", headers={"host": "acme.example.com"}).json() == {"tenant": "acme"}


class PostController(ApiController):
    posts = [{"id": 1, "title": "One"}, {"id": 2, "title": "Two"}, {"id": 3, "title": "Three"}]

    async def index(self):
        return self.paginate(list(self.posts))

    async def show(self, id):
        post = next((p for p in self.posts if p["id"] == id), None)
        if post is None:
            return self.error("Post not found", status_code=404)
        return self.success(post)

    async def store(self):
        data = await self.request.json()
        return self.created({"id": 4, **data})

    async def update(self, id):
        return self.success({"id": id, "updated": True})

    async def destroy(self, id):
        return self.success({"id": id, "deleted": True})


def test_resource_routes_and_pagination():
    app = Application("resource")
    app.resource("/posts", PostController)
    client = TestClient(app)

    listing = client.get("/posts?per_page=2&page=2")
    assert listing.status_code == 200
    body = listing.json()
    assert body["success"] is True
    assert [p["id"] for p in body["data"]] == [3]
    assert body["meta"] == {
        "page": 2,
        "per_page": 2,
        "total": 3,
        "pages": 2,
        "has_next": False,
        "has_previous": True,
    }
    assert client.get("/posts/2").json()["data"]["title"] == "Two"
    assert client.get("/posts/99").status_code == 404
    created = client.post("/posts", json_data={"title": "Four"})
    assert created.status_code == 201
    assert client.put("/posts/1").json()["data"]["updated"] is True
    assert client.patch("/posts/1").json()["data"]["updated"] is True
    assert client.delete("/posts/1").json()["data"]["deleted"] is True
    assert app.url_for("post.show", id=2) == "/posts/2"
    names = {r["name"] for r in app.list_routes()}
    assert {"post.index", "post.store", "post.show", "post.update", "post.destroy"} <= names


def test_resource_only_and_except():
    app = Application("resource-filter")
    app.resource("/posts", PostController, only=("index", "show"))
    client = TestClient(app)
    assert client.get("/posts").status_code == 200
    assert client.post("/posts", json_data={}).status_code == 405
    assert client.delete("/posts/1").status_code == 405


def test_controller_actions_and_binder():
    app = Application("controllers")
    store = {1: {"id": 1, "title": "Bound"}}

    class PageController(Controller):
        @action(("GET",), "/")
        async def index(self):
            return {"page": "index"}

        @action(("GET",), "/{id}")
        async def show(self, id):
            return {"post": id}

    app.controller(
        "/pages",
        PageController,
        binders={"id": lambda value, request: store.get(int(value))},
    )
    client = TestClient(app)
    assert client.get("/pages").json() == {"page": "index"}
    assert client.get("/pages/1").json() == {"post": {"id": 1, "title": "Bound"}}
    assert client.get("/pages/9").status_code == 404  # binder returned None


def test_handler_dependency_injection():
    app = Application("handler-di")

    class Greeter:
        def greet(self):
            return "hello from service"

    app.container.singleton(Greeter, Greeter)

    @app.get("/greet")
    async def greet(greeter: Greeter):
        return {"message": greeter.greet()}

    assert TestClient(app).get("/greet").json() == {"message": "hello from service"}


def test_controller_constructor_injection():
    app = Application("controller-di")

    class Repository:
        def all(self):
            return ["a", "b"]

    class ItemController(ApiController):
        def __init__(self, repo: Repository):
            super().__init__()
            self.repo = repo

        async def index(self):
            return self.success(self.repo.all())

    app.resource("/items", ItemController, only=("index",))
    assert TestClient(app).get("/items").json()["data"] == ["a", "b"]


@pytest.mark.parametrize("method", ["get", "post"])
def test_match_cache_still_correct(method):
    app = Application("cache")

    @app.get("/a/{id:int}")
    async def a(id: int):
        return {"id": id}

    client = TestClient(app)
    for value in (1, 2, 1, 3):
        assert client.get(f"/a/{value}").json() == {"id": value}
