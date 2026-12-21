"""Live PostgreSQL/MySQL ORM tests (env-gated, skipped by default).

Same opt-in contract as spanstack-database's live tests:

    SPANSTACK_LIVE_PG_URL='postgresql://postgres@/postgres?host=/path/to/socketdir' \
        pytest packages/spanstack-orm/tests/test_live_orm_servers.py
    SPANSTACK_LIVE_MYSQL_URL='mysql://root@127.0.0.1:3306/spanstack_test' \
        pytest packages/spanstack-orm/tests/test_live_orm_servers.py

Point these only at a disposable database; tables use a unique per-run
prefix and are dropped afterwards.
"""

from __future__ import annotations

import os
import uuid
from datetime import date
from decimal import Decimal

import pytest
from spanstack_database import Database
from spanstack_orm import (
    BelongsTo,
    BooleanField,
    DateField,
    DecimalField,
    HasMany,
    IntegerField,
    JsonField,
    ManyToMany,
    Model,
    StringField,
    UuidField,
)

_SERVERS = [
    pytest.param(("SPANSTACK_LIVE_PG_URL", "psycopg"), id="postgres"),
    pytest.param(("SPANSTACK_LIVE_MYSQL_URL", "pymysql"), id="mysql"),
]


@pytest.fixture(params=_SERVERS)
def live_models(request):
    env_var, driver = request.param
    url = os.environ.get(env_var)
    if not url:
        pytest.skip(f"{env_var} not set (live server tests are opt-in)")
    pytest.importorskip(driver, reason=f"{driver} driver not installed")
    database = Database(url)
    if not database.ping():
        database.close()
        pytest.fail(f"could not connect using {env_var} (value not shown)")
    prefix = f"spanstack_live_{uuid.uuid4().hex[:8]}"

    class LiveAuthor(Model):
        table = f"{prefix}_authors"
        id = IntegerField(primary_key=True, auto_increment=True)
        name = StringField()
        active = BooleanField(default=True)
        meta = JsonField(nullable=True)
        posts = HasMany("LivePost", foreign_key="author_id")

    class LivePost(Model):
        table = f"{prefix}_posts"
        id = IntegerField(primary_key=True, auto_increment=True)
        author_id = IntegerField(nullable=True)
        title = StringField()
        price = DecimalField(nullable=True)
        released = DateField(nullable=True)
        token = UuidField(nullable=True)
        author = BelongsTo(LiveAuthor, foreign_key="author_id")
        tags = ManyToMany("LiveTag", pivot_table=f"{prefix}_post_tag", pivot_columns=["note"])

    class LiveTag(Model):
        table = f"{prefix}_tags"
        id = IntegerField(primary_key=True, auto_increment=True)
        label = StringField()

    Model.set_database(database)
    for model in (LiveAuthor, LivePost, LiveTag):
        model.create_table()
    LivePost.tags.create_pivot_table()
    yield database, LiveAuthor, LivePost, LiveTag
    schema = database.schema()
    for suffix in ("post_tag", "posts", "tags", "authors"):
        schema.drop_table(f"{prefix}_{suffix}", if_exists=True)
    Model.set_database(None)
    Database.set_default(None)
    database.close()


def test_live_orm_crud_types_and_where_json(live_models):
    _database, Author, Post, _Tag = live_models
    ada = Author.create(name="Ada", active=False, meta={"limits": {"max": 9}})
    assert ada.id > 0
    fresh = Author.find(ada.id)
    assert fresh.active is False  # real boolean round-trip (PG BOOLEAN)
    assert fresh.meta == {"limits": {"max": 9}}
    assert Author.query().where("active", False).count() == 1
    assert Author.query().where_json("meta", "limits.max", 9).count() == 1
    assert Author.query().where_json("meta", "limits.max", 5).count() == 0

    token = uuid.uuid4()
    post = Post.create(title="Notes", price="19.99", released="2026-01-15", token=str(token))
    fresh_post = Post.find(post.id)
    assert fresh_post.price == Decimal("19.99")
    assert fresh_post.released == date(2026, 1, 15)
    assert fresh_post.token == token

    fresh.name = "Ada Lovelace"
    fresh.save()
    assert Author.find(ada.id).name == "Ada Lovelace"
    assert post.delete() is True
    assert Post.find(post.id) is None


def test_live_orm_relationships(live_models):
    _database, Author, Post, Tag = live_models
    ada = Author.create(name="Ada")
    post = ada.posts.create(title="Notes")
    assert post.author_id == ada.id
    assert post.author.name == "Ada"  # lazy belongs_to
    assert [p.title for p in ada.posts.all()] == ["Notes"]  # has_many

    authors = Author.query().with_("posts").get()  # eager loading
    assert [(a.name, [p.title for p in a.posts]) for a in authors] == [("Ada", ["Notes"])]
    posts = Post.query().with_("author").get()
    assert posts[0].author.name == "Ada"

    python = Tag.create(label="python")
    post.tags.attach(python, {"note": "primary"})
    assert [(t.label, t.pivot) for t in post.tags.all()] == [("python", {"note": "primary"})]
    eager = Post.query().with_("tags").get()
    assert [t.label for t in eager[0].tags] == ["python"]
    assert post.tags.detach() == 1
    assert post.tags.all() == []
