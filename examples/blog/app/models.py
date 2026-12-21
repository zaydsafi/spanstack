"""Blog models: Author / Post / Comment on spanstack_mvc.Model.

``rules`` are the validation rules the controllers validate against and
the model validates on save (string-rule syntax from spanstack-mvc).
"""

from __future__ import annotations

from typing import Any

from spanstack_mvc import Model
from spanstack_orm import BelongsTo, HasMany, IntegerField, StringField, TextField


class Author(Model):
    table = "authors"
    fillable = ["name"]
    rules = {"name": "required|max:60"}

    id = IntegerField(primary_key=True, auto_increment=True)
    name = StringField(max_length=60, unique=True)
    posts = HasMany("Post", foreign_key="author_id")
    comments = HasMany("Comment", foreign_key="author_id")


class Post(Model):
    table = "posts"
    fillable = ["title", "body", "author_id"]
    rules = {"title": "required|min:3|max:120", "body": "required|min:10"}

    id = IntegerField(primary_key=True, auto_increment=True)
    title = StringField(max_length=120)
    body = TextField()
    author_id = IntegerField(nullable=True)
    author = BelongsTo(Author, foreign_key="author_id")
    comments = HasMany("Comment", foreign_key="post_id")

    def serialize(self, *, with_comments: bool = False) -> dict[str, Any]:
        author = self.author
        data: dict[str, Any] = {
            "id": self.id,
            "title": self.title,
            "body": self.body,
            "author": author.name if author is not None else "anonymous",
            "author_id": self.author_id,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }
        if with_comments:
            data["comments"] = [comment.serialize() for comment in self.comments.all()]
        return data


class Comment(Model):
    table = "comments"
    fillable = ["body", "post_id", "author_id"]
    rules = {"body": "required|min:2|max:500"}

    id = IntegerField(primary_key=True, auto_increment=True)
    body = TextField()
    post_id = IntegerField()
    author_id = IntegerField(nullable=True)
    post = BelongsTo(Post, foreign_key="post_id")
    author = BelongsTo(Author, foreign_key="author_id")

    def serialize(self) -> dict[str, Any]:
        author = self.author
        return {
            "id": self.id,
            "post_id": self.post_id,
            "body": self.body,
            "author": author.name if author is not None else "anonymous",
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


def author_for(name: str | None) -> Author:
    """Find or create the Author row for a submitted display name."""
    return Author.first_or_create({"name": (name or "").strip() or "anonymous"})


def all_posts() -> list[dict[str, Any]]:
    posts = Post.query().with_("author").order_by("id").get()
    return [post.serialize() for post in posts]
