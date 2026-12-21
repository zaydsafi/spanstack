"""Web routes for the hello-world example.

Registered on the application by ``main.py`` through the
``spanstack_mvc.Route`` facade, which binds the ``ViewEngine`` to the
controllers so ``self.view(...)`` renders ``app/views/*.spans``.

Endpoint surface: the three original JSON endpoints are unchanged
(``/``, ``/users/{id}``, ``/hello/{name}`` — ``tests/test_example.py``
pins their exact shapes, so ``/`` stays JSON); the MVC conversion
adds the HTML pages ``/home`` and ``/users/{id}/page``.
"""

from __future__ import annotations

from typing import Any

from app.controllers import HomeController, UserController
from spanstack_mvc import Route, ViewEngine


def register(app: Any, views: ViewEngine) -> None:
    route = Route(app.router, views=views, app=app)

    # Original JSON endpoints (unchanged shapes).
    route.get("/", HomeController.index, name="api.home", controller=HomeController)
    route.get("/hello/{name}", HomeController.hello, name="hello", controller=HomeController)
    route.get("/users/{id}", UserController.show, name="users.show", controller=UserController)

    # HTML pages rendered from .spans views.
    route.get("/home", HomeController.home, name="home", controller=HomeController)
    route.get(
        "/users/{id}/page",
        UserController.page,
        name="users.page",
        controller=UserController,
    )
