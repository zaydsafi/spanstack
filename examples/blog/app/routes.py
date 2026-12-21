"""Blog routes: web resource + API resource + comments + health.

Registered through the spanstack-mvc ``Route`` facade (which binds the
``ViewEngine`` to the web controllers) and ``app.mvc_resource`` /
``app.resource`` for the resource routes.  Endpoint surface is unchanged
from the pre-MVC blog: ``/``, ``/posts/{id}``, ``POST /posts``,
``/api/posts`` CRUD, ``/api/posts/{id}/comments``, ``/health``.
"""

from __future__ import annotations

from typing import Any

from spanstack_mvc import Route, ViewEngine

from app.controllers import ApiPostController, CommentController, HomeController, PostController


def register(app: Any, views: ViewEngine, db: Any) -> None:
    route = Route(app.router, views=views, app=app)

    # Web: home page + /posts resource (index/create/show/store).
    route.get("/", HomeController.index, name="home", controller=HomeController)
    app.mvc_resource("/posts", PostController, views=views, name="posts")

    # JSON API: /api/posts CRUD + nested comments.
    app.resource("/api/posts", ApiPostController, name="api.posts")
    route.get(
        "/api/posts/{id:int}/comments",
        CommentController.index,
        name="api.post-comments",
        controller=CommentController,
    )
    route.post(
        "/api/posts/{id:int}/comments",
        CommentController.store,
        name="api.post-comments-create",
        controller=CommentController,
    )

    @app.get("/health", name="health")
    async def health():
        return {"status": "ok", "database": "ok" if db.ping() else "down"}
