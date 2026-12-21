"""Application MVC wiring: set_views/mvc/mvc_resource.

Core must not depend on spanstack-mvc, so these tests use a duck-typed
fake view engine and plain routing controllers.
"""

from spanstack_core import Application
from spanstack_http import TestClient
from spanstack_routing import Controller, action


class FakeViews:
    def __init__(self):
        self.router = None
        self.app = None
        self.rendered = []

    def render(self, name, context=None, request=None, **kwargs):
        self.rendered.append(name)
        return f"view:{name}"


class HomeController(Controller):
    @action(("GET",), "/")
    async def index(self):
        return {
            "views_is_app_views": self.views is self.app.views,
            "router_is_app_router": self.router is self.app.router,
            "rendered": self.views.render("home"),
        }


class PostController(Controller):
    async def index(self):
        return {"action": "index", "has_views": self.views is not None}

    async def create(self):
        return {"action": "create"}

    async def show(self, id):
        return {"action": "show", "id": id}

    async def edit(self, id):
        return {"action": "edit", "id": id}


def test_router_app_and_set_views():
    app = Application("mvc-core")
    assert app.router.app is app
    assert app.views is None
    views = FakeViews()
    assert app.set_views(views) is views
    assert app.views is views
    assert app.router.views is views
    assert views.router is app.router
    assert views.app is app


def test_application_mvc_registers_actions_and_injects():
    app = Application("mvc-core")
    views = FakeViews()
    routes = app.mvc("", HomeController, views=views)
    assert [route.name for route in routes] == ["home.index"]
    response = TestClient(app).get("/")
    assert response.json() == {
        "views_is_app_views": True,
        "router_is_app_router": True,
        "rendered": "view:home",
    }
    assert views.rendered == ["home"]


def test_application_mvc_resource_web_routes():
    app = Application("mvc-core")
    views = FakeViews()
    routes = app.mvc_resource("/posts", PostController, views=views, name="posts")
    assert [route.name for route in routes] == [
        "posts.index",
        "posts.create",
        "posts.show",
        "posts.edit",
    ]
    assert app.url_for("posts.show", id=4) == "/posts/4"
    client = TestClient(app)
    assert client.get("/posts").json() == {"action": "index", "has_views": True}
    assert client.get("/posts/create").json() == {"action": "create"}
    assert client.get("/posts/4/edit").json() == {"action": "edit", "id": 4}


def test_application_mvc_reuses_views_set_earlier():
    app = Application("mvc-core")
    views = FakeViews()
    app.set_views(views)
    app.mvc("", HomeController)
    assert TestClient(app).get("/").json()["views_is_app_views"] is True
