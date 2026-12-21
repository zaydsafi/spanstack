import pytest
from spanstack_database import Database, DatabaseError


@pytest.fixture()
def db():
    database = Database("sqlite:///:memory:")

    def users(t):
        t.id()
        t.string("name")
        t.string("email").unique()
        t.integer("age")
        t.string("city")
        t.datetime("deleted_at")

    def posts(t):
        t.id()
        t.bigint("user_id")
        t.string("title")
        t.integer("likes")

    database.schema().create_table("users", users)
    database.schema().create_table("posts", posts)
    database.table("users").insert_many(
        [
            {"name": "Ahmad", "email": "ahmad@example.com", "age": 30, "city": "Kabul"},
            {"name": "Sara", "email": "sara@example.com", "age": 25, "city": "Herat"},
            {"name": "Omar", "email": "omar@example.com", "age": 40, "city": "Kabul"},
            {"name": "Layla", "email": "layla@example.com", "age": 35, "city": "Mazar"},
        ]
    )
    database.table("posts").insert_many(
        [
            {"user_id": 1, "title": "Hello", "likes": 10},
            {"user_id": 1, "title": "World", "likes": 5},
            {"user_id": 2, "title": "Sara post", "likes": 7},
        ]
    )
    yield database
    database.close()


def test_insert_returns_id_and_first(db):
    new_id = db.table("users").insert(
        {"name": "Bilal", "email": "bilal@example.com", "age": 22, "city": "Kabul"}
    )
    assert new_id == 5
    row = db.table("users").where("id", new_id).first()
    assert row["name"] == "Bilal"


def test_insert_many_returns_count(db):
    assert db.table("posts").insert_many([]) == 0
    assert db.table("posts").insert_many([{"user_id": 3, "title": "X", "likes": 1}]) == 1
    assert db.table("posts").count() == 4


def test_where_variants(db):
    assert db.table("users").where("city", "Kabul").count() == 2
    assert db.table("users").where("age", ">", 30).count() == 2
    assert db.table("users").where({"city": "Kabul", "age": 30}).count() == 1
    assert db.table("users").where("age", ">=", 30).where("age", "<", 40).count() == 2
    assert db.table("users").where("name", "!=", "Ahmad").count() == 3
    assert db.table("users").where_in("city", ["Kabul", "Herat"]).count() == 3
    assert db.table("users").where_not_in("city", ["Kabul", "Herat"]).count() == 1
    assert db.table("users").where_in("city", []).count() == 0
    assert db.table("users").where_between("age", 26, 39).count() == 2
    assert db.table("users").where_like("name", "A%").count() == 1
    assert db.table("users").where_null("deleted_at").count() == 4
    assert db.table("users").where_not_null("deleted_at").count() == 0
    assert db.table("users").where("deleted_at", None).count() == 4
    assert db.table("users").where("city", "Herat").or_where("city", "Mazar").count() == 2


def test_where_group_nested(db):
    rows = (
        db.table("users")
        .where("city", "Kabul")
        .where_group(lambda q: q.where("age", "<", 35).or_where("name", "Omar"))
        .order_by("id")
        .get()
    )
    assert [r["name"] for r in rows] == ["Ahmad", "Omar"]


def test_select_columns_alias_distinct_order_limit_offset(db):
    rows = (
        db.table("users")
        .select("name as full_name", "age")
        .order_by("age", "desc")
        .limit(2)
        .offset(1)
        .get()
    )
    assert rows == [
        {"full_name": "Layla", "age": 35},
        {"full_name": "Ahmad", "age": 30},
    ]
    cities = db.table("users").select("city").distinct().order_by("city").get()
    assert [r["city"] for r in cities] == ["Herat", "Kabul", "Mazar"]


def test_joins(db):
    rows = (
        db.table("users")
        .select("users.name", "posts.title")
        .join("posts", "users.id", "=", "posts.user_id")
        .order_by("posts.id")
        .get()
    )
    assert rows == [
        {"name": "Ahmad", "title": "Hello"},
        {"name": "Ahmad", "title": "World"},
        {"name": "Sara", "title": "Sara post"},
    ]
    left = (
        db.table("users")
        .select("users.name", "posts.title")
        .left_join("posts", "users.id", "=", "posts.user_id")
        .where_null("posts.id")
        .order_by("users.id")
        .get()
    )
    assert [r["name"] for r in left] == ["Omar", "Layla"]


def test_group_by_having_and_aggregates(db):
    rows = (
        db.table("users")
        .select("city")
        .group_by("city")
        .having("city", "!=", "Mazar")
        .order_by("city")
        .get()
    )
    assert [r["city"] for r in rows] == ["Herat", "Kabul"]
    assert db.table("users").count() == 4
    assert db.table("users").sum("age") == 130
    assert db.table("users").avg("age") == 32.5
    assert db.table("users").min("age") == 25
    assert db.table("users").max("age") == 40
    assert db.table("users").where("city", "Kabul").exists() is True
    assert db.table("users").where("city", "Nowhere").exists() is False


def test_paginate(db):
    page1 = db.table("users").order_by("id").paginate(page=1, per_page=3)
    assert page1["total"] == 4
    assert page1["pages"] == 2
    assert len(page1["data"]) == 3
    assert page1["has_next"] is True
    assert page1["has_previous"] is False
    page2 = db.table("users").order_by("id").paginate(page=2, per_page=3)
    assert len(page2["data"]) == 1
    assert page2["has_next"] is False
    assert page2["has_previous"] is True


def test_update_and_delete(db):
    assert db.table("users").where("city", "Kabul").update({"city": "Kabul City"}) == 2
    assert db.table("users").where("city", "Kabul City").count() == 2
    assert db.table("users").where("name", "Layla").delete() == 1
    assert db.table("users").count() == 3


def test_upsert_insert_then_update(db):
    assert (
        db.table("users").upsert(
            {"email": "new@example.com", "name": "New", "age": 20, "city": "Kabul"},
            ["email"],
        )
        == 1
    )
    assert (
        db.table("users").upsert(
            {"email": "new@example.com", "name": "Renamed", "age": 21, "city": "Herat"},
            ["email"],
            update_columns=["name", "age"],
        )
        == 1
    )
    row = db.table("users").where("email", "new@example.com").first()
    assert row["name"] == "Renamed"
    assert row["age"] == 21
    assert row["city"] == "Kabul"  # not in update_columns
    assert db.table("users").where("email", "new@example.com").count() == 1


def test_to_sql_and_clone(db):
    builder = db.table("users").where("age", ">", 30).order_by("name").limit(5)
    sql, params = builder.to_sql()
    assert sql == 'SELECT * FROM "users" WHERE "age" > ? ORDER BY "name" ASC LIMIT ?'
    assert params == [30, 5]
    clone = builder.clone().where("city", "Kabul")
    assert clone.count() == 1
    assert builder.count() == 2  # original untouched


def test_operator_whitelist(db):
    with pytest.raises(DatabaseError):
        db.table("users").where("age", "regexp", "x")
    with pytest.raises(DatabaseError):
        db.table("users").order_by("age", "sideways")


def test_sql_injection_values_are_bound(db):
    evil = "x' OR '1'='1"
    db.table("users").insert(
        {"name": evil, "email": "evil@example.com", "age": 1, "city": "Nowhere"}
    )
    # The literal value matches exactly one row; the classic payload matches none.
    assert db.table("users").where("name", evil).count() == 1
    assert db.table("users").where("name", "' OR 1=1 --").count() == 0
    assert db.table("users").where("name", "Ahmad' OR '1'='1").count() == 0

    drop = "Robert'); DROP TABLE users;--"
    db.table("users").insert(
        {"name": drop, "email": "bobby@example.com", "age": 2, "city": "Nowhere"}
    )
    assert "users" in db.tables()
    assert db.table("users").where("name", drop).count() == 1

    # Injection through update/delete values and IN lists.
    assert db.table("users").where_in("name", ["' OR 1=1 --", "Ahmad"]).count() == 1
    db.table("users").where("name", "Ahmad").update({"city": "K'; DROP TABLE users;--"})
    assert "users" in db.tables()
    assert db.table("users").where("name", "Ahmad").first()["city"].startswith("K';")


def test_sql_injection_identifiers_rejected(db):
    with pytest.raises(DatabaseError):
        db.table("users; DROP TABLE users").get()
    with pytest.raises(DatabaseError):
        db.table("users").where("name = 'x' OR 1=1 --", "y").get()
    with pytest.raises(DatabaseError):
        db.table("users").insert({"name); DROP TABLE users;--": "x"})
    assert db.table("users").count() == 4


def test_where_like_escape_and_or(db):
    db.table("users").insert(
        {"name": "100%_done!", "email": "pct@example.com", "city": "Kabul", "age": 20}
    )
    # Escaped % and _ match literally, not as wildcards.
    assert db.table("users").where_like("name", "%100!%!_done!!%", escape="!").count() == 1
    assert db.table("users").where_like("name", "%100!%x%", escape="!").count() == 0
    rows = (
        db.table("users")
        .where_group(
            lambda q: q.where_like("name", "Ahmad").or_where_like("name", "100!%%", escape="!")
        )
        .get()
    )
    assert {row["name"] for row in rows} == {"Ahmad", "100%_done!"}
