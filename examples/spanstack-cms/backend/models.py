# CMS data models (spanstack-orm on spanstack-database / SQLite).
# Users/roles come from spanstack-auth (users, roles, role_user tables).
from __future__ import annotations

from spanstack_orm import (
    DateTimeField,
    IntegerField,
    Model,
    StringField,
    TextField,
)

POST_STATUSES = ("draft", "published", "scheduled", "archived")
PAGE_STATUSES = ("draft", "published")
COMMENT_STATUSES = ("pending", "approved", "rejected", "spam")
ROLES = ("admin", "editor", "author", "subscriber")
ROLE_RANK = {"subscriber": 1, "author": 2, "editor": 3, "admin": 4}


class Category(Model):
    table = "cms_categories"
    fillable = ["name", "slug", "description"]

    id = IntegerField(primary_key=True, auto_increment=True)
    name = StringField(max_length=120)
    slug = StringField(max_length=180, unique=True, index=True)
    description = TextField(default="")
    created_at = DateTimeField(nullable=True)
    updated_at = DateTimeField(nullable=True)


class Tag(Model):
    table = "cms_tags"
    fillable = ["name", "slug"]

    id = IntegerField(primary_key=True, auto_increment=True)
    name = StringField(max_length=80)
    slug = StringField(max_length=180, unique=True, index=True)
    created_at = DateTimeField(nullable=True)
    updated_at = DateTimeField(nullable=True)


class Post(Model):
    table = "cms_posts"
    fillable = [
        "title",
        "slug",
        "excerpt",
        "body",
        "status",
        "featured_image",
        "seo_title",
        "seo_description",
        "category_id",
        "publish_at",
    ]

    id = IntegerField(primary_key=True, auto_increment=True)
    author_id = IntegerField(index=True, references=("users", "id"), on_delete="cascade")
    category_id = IntegerField(nullable=True, index=True)
    title = StringField(max_length=240)
    slug = StringField(max_length=200, unique=True, index=True)
    excerpt = TextField(default="")
    body = TextField(default="")
    status = StringField(max_length=20, default="draft", choices=list(POST_STATUSES), index=True)
    featured_image = StringField(max_length=500, default="")
    seo_title = StringField(max_length=240, default="")
    seo_description = TextField(default="")
    publish_at = DateTimeField(nullable=True)
    created_at = DateTimeField(nullable=True)
    updated_at = DateTimeField(nullable=True)


class PostTag(Model):
    table = "cms_post_tags"
    fillable = ["post_id", "tag_id"]

    id = IntegerField(primary_key=True, auto_increment=True)
    post_id = IntegerField(index=True)
    tag_id = IntegerField(index=True)
    created_at = DateTimeField(nullable=True)
    updated_at = DateTimeField(nullable=True)


class Page(Model):
    table = "cms_pages"
    fillable = ["title", "slug", "body", "status", "seo_title", "seo_description", "sort_order"]

    id = IntegerField(primary_key=True, auto_increment=True)
    author_id = IntegerField(index=True, references=("users", "id"), on_delete="cascade")
    title = StringField(max_length=240)
    slug = StringField(max_length=200, unique=True, index=True)
    body = TextField(default="")
    status = StringField(max_length=20, default="draft", choices=list(PAGE_STATUSES), index=True)
    seo_title = StringField(max_length=240, default="")
    seo_description = TextField(default="")
    sort_order = IntegerField(default=0)
    created_at = DateTimeField(nullable=True)
    updated_at = DateTimeField(nullable=True)


class Comment(Model):
    table = "cms_comments"
    fillable = ["post_id", "author_name", "author_email", "body", "status"]

    id = IntegerField(primary_key=True, auto_increment=True)
    post_id = IntegerField(index=True)
    user_id = IntegerField(nullable=True, index=True)
    author_name = StringField(max_length=120)
    author_email = StringField(max_length=254, default="")
    body = TextField(default="")
    status = StringField(
        max_length=20, default="pending", choices=list(COMMENT_STATUSES), index=True
    )
    created_at = DateTimeField(nullable=True)
    updated_at = DateTimeField(nullable=True)


class Media(Model):
    table = "cms_media"
    fillable = ["filename", "original_name", "content_type", "size", "alt_text"]

    id = IntegerField(primary_key=True, auto_increment=True)
    uploader_id = IntegerField(index=True)
    filename = StringField(max_length=255, unique=True, index=True)
    original_name = StringField(max_length=255, default="")
    content_type = StringField(max_length=120, default="application/octet-stream")
    size = IntegerField(default=0)
    alt_text = StringField(max_length=240, default="")
    created_at = DateTimeField(nullable=True)
    updated_at = DateTimeField(nullable=True)


class Setting(Model):
    table = "cms_settings"
    fillable = ["key", "value"]

    id = IntegerField(primary_key=True, auto_increment=True)
    key = StringField(max_length=120, unique=True, index=True)
    value = TextField(default="")
    created_at = DateTimeField(nullable=True)
    updated_at = DateTimeField(nullable=True)


class MenuItem(Model):
    table = "cms_menu_items"
    fillable = ["label", "url", "location", "sort_order"]

    id = IntegerField(primary_key=True, auto_increment=True)
    label = StringField(max_length=120)
    url = StringField(max_length=500)
    location = StringField(
        max_length=20, default="header", choices=["header", "footer"], index=True
    )
    sort_order = IntegerField(default=0)
    created_at = DateTimeField(nullable=True)
    updated_at = DateTimeField(nullable=True)


class ActivityLog(Model):
    table = "cms_activity_log"
    fillable = ["user_id", "action", "subject_type", "subject_id", "detail"]

    id = IntegerField(primary_key=True, auto_increment=True)
    user_id = IntegerField(nullable=True, index=True)
    action = StringField(max_length=80, index=True)
    subject_type = StringField(max_length=60, default="")
    subject_id = IntegerField(nullable=True)
    detail = TextField(default="")
    created_at = DateTimeField(nullable=True)
    updated_at = DateTimeField(nullable=True)


ALL_MODELS: list[type[Model]] = [
    Category,
    Tag,
    Post,
    PostTag,
    Page,
    Comment,
    Media,
    Setting,
    MenuItem,
    ActivityLog,
]
