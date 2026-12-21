"""CRUD, casting, mass assignment, queries, pagination, bulk, inference."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

import pytest
from spanstack_orm import (
    BooleanField,
    DateField,
    DecimalField,
    IntegerField,
    JsonField,
    MassAssignmentError,
    Model,
    ModelNotFoundError,
    StringField,
    UuidField,
    model_binder,
)


def make_author():
    class Author(Model):
        fillable = ["name", "age"]
        id = IntegerField(primary_key=True, auto_increment=True)
        name = StringField()
        age = IntegerField(default=0)

    Author.create_table()
    return Author


def test_crud_timestamps_and_dirty(db):
    Author = make_author()
    author = Author.create(name="Ada", age=36)
    assert author.id == 1
    assert author.created_at is not None and author.updated_at is not None
    assert not author.is_dirty()

    author.name = "Ada Lovelace"
    assert author.is_dirty() and author.is_dirty("name")
    assert author.dirty_fields == {"name": "Ada Lovelace"}
    assert author.original["name"] == "Ada"
    assert author.save() is author
    assert not author.is_dirty()
    assert Author.find(1).name == "Ada Lovelace"

    assert author.delete() is True
    assert Author.find(1) is None
    assert Author.count() == 0


def test_casting_round_trip(db):
    class Product(Model):
        id = IntegerField(primary_key=True, auto_increment=True)
        name = StringField()
        active = BooleanField(default=True)
        price = DecimalField()
        released = DateField(nullable=True)
        meta = JsonField(nullable=True)
        token = UuidField(nullable=True)

    Product.create_table()
    token = UUID("12345678-1234-5678-1234-567812345678")
    product = Product.create(
        name="Widget",
        active=False,
        price="19.99",
        released="2026-01-15",
        meta={"tags": ["a", "b"], "stock": 3},
        token=str(token),
    )
    assert product.price == Decimal("19.99")
    assert product.released == date(2026, 1, 15)
    assert product.token == token

    fresh = Product.find(product.id)
    assert fresh.active is False
    assert fresh.price == Decimal("19.99")
    assert fresh.released == date(2026, 1, 15)
    assert fresh.meta == {"tags": ["a", "b"], "stock": 3}
    assert fresh.token == token
    assert isinstance(fresh.created_at, datetime)
    data = fresh.to_dict()
    assert data["price"] == "19.99" and data["token"] == str(token)
    assert '"Widget"' in fresh.to_json()


def test_mass_assignment_guard(db):
    Author = make_author()
    with pytest.raises(MassAssignmentError):
        Author(name="Ada", id=99)
    with pytest.raises(MassAssignmentError):
        Author.create(name="Ada", is_admin=True)
    author = Author(name="Ada")
    author.id = 5  # direct assignment always allowed
    assert author.id == 5
    with pytest.raises(MassAssignmentError):
        author.fill(age=1, nope=2)

    class Guarded(Model):
        guarded = ["secret"]
        id = IntegerField(primary_key=True, auto_increment=True)
        name = StringField()
        secret = StringField(nullable=True)

    Guarded.create_table()
    assert Guarded.create(name="x").name == "x"
    with pytest.raises(MassAssignmentError):
        Guarded(name="x", secret="s")

    class Open(Model):
        id = IntegerField(primary_key=True, auto_increment=True)
        name = StringField()

    Open.create_table()
    assert Open.create(name="y").id == 1
    with pytest.raises(MassAssignmentError):  # pk not mass-assignable by default
        Open(id=3, name="y")


def test_find_or_fail_and_first_or_create(db):
    Author = make_author()
    with pytest.raises(ModelNotFoundError):
        Author.find_or_fail(42)
    ada = Author.first_or_create({"name": "Ada"}, {"age": 36})
    again = Author.first_or_create({"name": "Ada"}, {"age": 99})
    assert again.id == ada.id and again.age == 36
    updated = Author.update_or_create({"name": "Ada"}, {"age": 37})
    assert updated.id == ada.id and updated.age == 37
    created = Author.update_or_create({"name": "Grace"}, {"age": 85})
    assert created.id != ada.id and Author.count() == 2


def test_query_scopes_paginate_chunk_bulk(db):
    class Post(Model):
        id = IntegerField(primary_key=True, auto_increment=True)
        title = StringField()
        views = IntegerField(default=0)
        published = BooleanField(default=False)

        @classmethod
        def scope_is_published(cls, query):
            return query.where("published", True)

        @classmethod
        def scope_popular(cls, query, minimum=100):
            return query.where("views", ">=", minimum)

    Post.create_table()
    inserted = Post.insert_many(
        [{"title": f"Post {i}", "views": i * 10, "published": i % 2 == 0} for i in range(1, 26)]
    )
    assert inserted == 25
    assert Post.query().is_published().count() == 12
    assert Post.is_published().popular(200).count() == 3
    assert Post.where("views", ">", 240).count() == 1
    assert Post.query().where_in("views", [10, 20]).count() == 2
    assert Post.query().where_between("views", 10, 30).count() == 3
    assert Post.query().where_like("title", "Post 2%").count() == 7
    assert (
        Post.query()
        .where_group(lambda q: q.where("views", "<", 20).or_where("views", ">", 240))
        .count()
        == 2
    )
    assert Post.query().order_by("views", "desc").first().views == 250
    assert Post.query().sum("views") == sum(i * 10 for i in range(1, 26))

    page = Post.query().order_by("id").paginate(page=2, per_page=10)
    assert page["total"] == 25 and page["pages"] == 3
    assert len(page["data"]) == 10 and page["data"][0].title == "Post 11"
    assert page["has_next"] and page["has_previous"]

    seen = []
    processed = Post.chunk(10, lambda batch: seen.extend(p.id for p in batch))
    assert processed == 25 and seen == list(range(1, 26))

    assert Post.query().where("published", False).update({"views": 0}) == 13
    assert Post.query().where("views", 0).count() == 13
    assert Post.query().where("views", 0).delete() == 13
    assert Post.count() == 12


def test_sql_injection_via_where_value(db):
    Author = make_author()
    Author.create(name="Ada")
    Author.create(name="Grace")
    assert Author.where("name", "Ada' OR '1'='1").count() == 0
    assert Author.where("name", "'; DROP TABLE authors; --").count() == 0
    assert Author.count() == 2  # table intact


def test_table_name_inference(db):
    class Post(Model):
        id = IntegerField(primary_key=True, auto_increment=True)

    class Category(Model):
        id = IntegerField(primary_key=True, auto_increment=True)

    class Person(Model):
        id = IntegerField(primary_key=True, auto_increment=True)

    class BlogPost(Model):
        id = IntegerField(primary_key=True, auto_increment=True)

    assert Post.table == "posts"
    assert Category.table == "categories"
    assert Person.table == "people"
    assert BlogPost.table == "blog_posts"


def test_model_binder(db):
    Author = make_author()
    ada = Author.create(name="Ada")
    bind = model_binder(Author)
    assert bind(ada.id) == ada
    assert bind(str(ada.id)) == ada
    assert bind(999) is None
    assert bind(None) is None
    by_name = model_binder(Author, key="name")
    assert by_name("Ada") == ada
    assert by_name("Nobody") is None


def test_create_table_via_schema_builder(db):
    Author = make_author()
    Author.drop_table()
    Author.create_table(db.schema())
    assert Author.create(name="Ada", age=36).id == 1
    Author.drop_table(db.schema())
    assert "authors" not in db.tables()


def test_refresh_and_equality(db):
    Author = make_author()
    ada = Author.create(name="Ada")
    copy = Author.find(ada.id)
    assert copy == ada and hash(copy) == hash(ada)
    copy.update(name="Changed")
    assert ada.name == "Ada"
    ada.refresh()
    assert ada.name == "Changed"
    assert repr(ada).startswith("<Author id=1")


def test_more_fields_choices_and_query_shapes(db):
    from spanstack_orm import BigIntegerField, BinaryField, FloatField, OrmError, TextField

    class Note(Model):
        id = BigIntegerField(primary_key=True, auto_increment=True)
        body = TextField(nullable=True)
        score = FloatField(default=0.0)
        blob = BinaryField(nullable=True)
        status = StringField(default="draft", choices=["draft", "live"])

    Note.create_table()
    note = Note.create(body="hi", score=1.5, blob=b"\x00\x01", status="live")
    fresh = Note.find(note.id)
    assert fresh.blob == b"\x00\x01" and fresh.score == 1.5 and fresh.status == "live"
    with pytest.raises(OrmError):
        Note(status="bogus")
    Note.create(body=None, status="draft")
    assert Note.query().where_null("body").count() == 1
    assert Note.query().where_not_null("body").count() == 1
    assert Note.query().where_not_in("status", ["live"]).count() == 1
    assert Note.query().where("status", "live").or_where("score", ">", 99).count() == 1
    rows = Note.query().select("id", "status").order_by("id").get()
    assert [r.status for r in rows] == ["live", "draft"]
    assert Note.query().select("status").distinct().count() == 2
    sql, params = Note.query().where("status", "live").to_sql()
    assert "?" in sql and params == ["live"]


def test_database_default_and_connection_override(db):
    from spanstack_database import Database

    Author = make_author()
    Author.create(name="Ada")
    Model.set_database(None)
    Database.set_default(db)
    try:
        assert Author.count() == 1  # falls back to Database.default()
    finally:
        Database.set_default(None)
        Model.set_database(db)
    assert Author.get_connection() is Author.get_connection()  # cached


def test_to_dict_include_relations(db):
    from spanstack_orm import BelongsTo, HasMany

    class Writer(Model):
        table = "writers"
        id = IntegerField(primary_key=True, auto_increment=True)
        name = StringField()
        books = HasMany("Book", foreign_key="writer_id")

    class Book(Model):
        table = "books"
        id = IntegerField(primary_key=True, auto_increment=True)
        writer_id = IntegerField(nullable=True)
        title = StringField()
        writer = BelongsTo(Writer, foreign_key="writer_id")

    Writer.create_table()
    Book.create_table()
    writer = Writer.create(name="Ada")
    writer.books.create(title="Notes")
    loaded = Writer.query().with_("books").first()
    data = loaded.to_dict(include_relations=True)
    assert data["books"][0]["title"] == "Notes"
    assert "books" not in loaded.to_dict()


def test_where_like_escape_and_or(db):
    class Note(Model):
        table = "like_notes"
        fillable = ["title"]
        id = IntegerField(primary_key=True, auto_increment=True)
        title = StringField()

    Note.create_table()
    Note.create(title="100%_done!")
    Note.create(title="1000 done")
    Note.create(title="other")
    assert Note.query().where_like("title", "%100!%!_done!!%", escape="!").count() == 1
    rows = (
        Note.query()
        .where_group(
            lambda q: q.where_like("title", "other").or_where_like("title", "100!%%", escape="!")
        )
        .get()
    )
    assert {row.title for row in rows} == {"other", "100%_done!"}
