"""Blog controllers: web (HTML views) + API (JSON envelope).

Web actions render ``.spans`` views through ``self.view``; API actions
return the standard ``{success, data, meta?}`` envelope through
``self.json``.  Validation goes through ``self.validate`` with the model
rules (plus the optional submitted author name), so invalid input is a
422 with structured field errors, exactly as before the MVC rewrite.
"""

from __future__ import annotations

from typing import Any

from spanstack_mvc import Controller

from app.models import Comment, Post, all_posts, author_for

POST_RULES = {**Post.rules, "author": "max:60"}
COMMENT_RULES = {**Comment.rules, "author": "max:60"}


class HomeController(Controller):
    """GET / — post list + new-post form."""

    async def index(self):
        return self.view("posts/index", {"posts": all_posts(), "notice": ""})


class PostController(Controller):
    """Web resource for /posts (index/create/show/store)."""

    async def index(self):
        return self.view("posts/index", {"posts": all_posts(), "notice": ""})

    async def create(self):
        # The new-post form lives on the index page.
        return self.view("posts/index", {"posts": all_posts(), "notice": "Write a new post below."})

    async def show(self, id: int):
        post = Post.find(id)
        if post is None:
            return self.abort(404)
        return self.view("posts/show", {"post": post.serialize(with_comments=True)})

    async def store(self):
        data = await self.validate(POST_RULES)
        author = author_for(data.pop("author", None))
        post = Post.create_validated(author_id=author.id, **data)
        return self.redirect("posts.show", status=303, id=post.id)


class ApiPostController(Controller):
    """JSON API resource for /api/posts (ORM-backed, envelope responses)."""

    async def index(self):
        items = all_posts()
        query = self.request.query_params if self.request is not None else {}
        page = max(1, _int_or(query.get("page"), 1))
        per_page = min(100, max(1, _int_or(query.get("per_page"), 20)))
        total = len(items)
        pages = (total + per_page - 1) // per_page if total else 0
        start = (page - 1) * per_page
        return self.json(
            {
                "success": True,
                "data": items[start : start + per_page],
                "meta": {
                    "page": page,
                    "per_page": per_page,
                    "total": total,
                    "pages": pages,
                    "has_next": page < pages,
                    "has_previous": page > 1,
                },
            }
        )

    async def show(self, id: int):
        post = Post.find(id)
        if post is None:
            return self._not_found()
        return self.json({"success": True, "data": post.serialize(with_comments=True)})

    async def store(self):
        data = await self.validate(POST_RULES)
        author = author_for(data.pop("author", None))
        post = Post.create_validated(author_id=author.id, **data)
        return self.json({"success": True, "data": post.serialize()}, status=201)

    async def update(self, id: int):
        post = Post.find(id)
        if post is None:
            return self._not_found()
        data = await self.validate(POST_RULES)
        author = author_for(data.pop("author", None))
        post.fill(author_id=author.id, **data)
        post.save()
        return self.json({"success": True, "data": post.serialize()})

    async def destroy(self, id: int):
        post = Post.find(id)
        if post is None:
            return self._not_found()
        post.delete()
        return self.json({"success": True, "data": {"id": id, "deleted": True}})

    def _not_found(self):
        return self.json(
            {"success": False, "error": {"status": 404, "message": "Post not found"}},
            status=404,
        )


class CommentController(Controller):
    """JSON comments under /api/posts/{id}/comments."""

    async def index(self, id: int):
        post = Post.find(id)
        if post is None:
            return self._not_found()
        return self.json({"success": True, "data": [c.serialize() for c in post.comments.all()]})

    async def store(self, id: int):
        post = Post.find(id)
        if post is None:
            return self._not_found()
        data = await self.validate(COMMENT_RULES)
        author = author_for(data.pop("author", None))
        comment = post.comments.create(author_id=author.id, **data)
        return self.json({"success": True, "data": comment.serialize()})

    def _not_found(self):
        return self.json(
            {"success": False, "error": {"status": 404, "message": "Post not found"}},
            status=404,
        )


def _int_or(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default
