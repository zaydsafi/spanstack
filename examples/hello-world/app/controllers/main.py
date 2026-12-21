"""Controllers for the hello-world example (the ``C`` in MVC).

``HomeController`` serves the HTML home page (``/home``, rendered from
``app/views/home.spans``) plus the original JSON greeting endpoints;
``UserController`` serves a user as JSON (``/users/{id}``, unchanged
from the pre-MVC example) and as an HTML page (``/users/{id}/page``,
rendered from ``app/views/user.spans``).  Both read through the
``User`` model — no hard-coded user dicts in the controllers.
"""

from __future__ import annotations

from typing import Any

from spanstack_mvc import Controller

from app.models import User


class HomeController(Controller):
    """Home page (HTML) + the original JSON greetings."""

    async def index(self) -> Any:
        """GET / — original JSON welcome (kept: tests pin this shape)."""
        return {"message": "Welcome to Spanstack"}

    async def home(self) -> Any:
        """GET /home — HTML home page from ``home.spans``."""
        return self.view(
            "home",
            {"title": "Welcome to Spanstack", "users": User.all()},
        )

    async def hello(self, name: str) -> Any:
        """GET /hello/{name} — original JSON greeting + query echo."""
        query = self.request.query_params if self.request is not None else {}
        return {"hello": name, "query": query}


class UserController(Controller):
    """One user, as JSON (original) or as an HTML page (new)."""

    async def show(self, id: int) -> Any:
        """GET /users/{id} — original JSON shape, via the model."""
        return {"user_id": User.find(id).id}

    async def page(self, id: int) -> Any:
        """GET /users/{id}/page — HTML user page from ``user.spans``."""
        user = User.find(id)
        return self.view("user", {"title": user.greeting, "user": user})
