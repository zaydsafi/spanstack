import pytest
from spanstack_database import Column, Database, DatabaseError


@pytest.fixture()
def db():
    database = Database("sqlite:///:memory:")
    yield database
    database.close()


def test_create_table_all_column_kinds(db):
    def build(t):
        t.id()
        t.string("name", 100).nullable(False)
        t.text("bio")
        t.integer("age").default(18)
        t.bigint("score")
        t.boolean("active")
        t.float_("ratio")
        t.decimal("balance", 12, 2)
        t.date("born_on")
        t.datetime("seen_at")
        t.json_("meta")
        t.uuid("token").unique()
        t.binary("avatar")
        t.timestamps()
        t.soft_deletes()

    db.schema().create_table("people", build)
    assert db.schema().has_table("people")
    names = [c["name"] for c in db.schema().columns("people")]
    assert names == [
        "id",
        "name",
        "bio",
        "age",
        "score",
        "active",
        "ratio",
        "balance",
        "born_on",
        "seen_at",
        "meta",
        "token",
        "avatar",
        "created_at",
        "updated_at",
        "deleted_at",
    ]
    columns = {c["name"]: c for c in db.schema().columns("people")}
    assert columns["id"]["primary_key"] is True
    assert columns["name"]["nullable"] is False
    assert columns["bio"]["nullable"] is True

    db.table("people").insert({"name": "Ahmad", "meta": {"lang": "ps"}, "active": True})
    row = db.table("people").first()
    assert row["age"] == 18  # default applied
    assert row["active"] == 1
    assert row["meta"] == '{"lang": "ps"}'


def test_create_table_from_column_list_and_if_not_exists(db):
    columns = [
        Column("id", "bigint", primary_key=True, auto_increment=True),
        Column("label", "string"),
    ]
    db.schema().create_table("tags", columns)
    db.schema().create_table("tags", columns, if_not_exists=True)  # no error
    with pytest.raises(DatabaseError):
        db.schema().create_table("tags", columns)


def test_drop_and_rename_table(db):
    db.schema().create_table("old_name", lambda t: t.id())
    db.schema().rename_table("old_name", "new_name")
    assert db.schema().has_table("new_name")
    assert not db.schema().has_table("old_name")
    db.schema().drop_table("new_name")
    db.schema().drop_table("new_name", if_exists=True)
    assert db.tables() == []


def test_add_and_drop_column(db):
    db.schema().create_table("items", lambda t: (t.id(), t.string("name")))
    db.table("items").insert({"name": "one"})
    assert not db.schema().has_column("items", "price")
    db.schema().add_column("items", Column("price", "integer", default=0, index=True))
    assert db.schema().has_column("items", "price")
    assert db.table("items").first()["price"] == 0
    db.schema().drop_column("items", "price")
    assert not db.schema().has_column("items", "price")


def test_indexes(db):
    def build(t):
        t.id()
        t.string("email").index()
        t.string("city")
        t.index(["city", "email"], unique=True, name="uniq_city_email")

    db.schema().create_table("accounts", build)
    db.table("accounts").insert({"email": "a@example.com", "city": "Kabul"})
    with pytest.raises(DatabaseError):  # unique composite index enforced
        db.table("accounts").insert({"email": "a@example.com", "city": "Kabul"})
    db.schema().create_index("accounts", ["city"])
    db.schema().drop_index("idx_accounts_city")
    db.schema().drop_index("uniq_city_email")


def test_foreign_key_enforcement(db):
    db.schema().create_table("authors", lambda t: (t.id(), t.string("name")))

    def books(t):
        t.id()
        t.bigint("author_id")
        t.string("title")
        t.foreign("author_id", "authors", "id", on_delete="cascade")

    db.schema().create_table("books", books)
    author_id = db.table("authors").insert({"name": "Ahmad"})
    db.table("books").insert({"author_id": author_id, "title": "Poems"})
    with pytest.raises(DatabaseError):  # orphan row rejected (FK pragma on)
        db.table("books").insert({"author_id": 9999, "title": "Orphan"})
    db.table("authors").where("id", author_id).delete()
    assert db.table("books").count() == 0  # ON DELETE CASCADE


def test_inline_references(db):
    db.schema().create_table("teams", lambda t: t.id())

    def members(t):
        t.id()
        t.bigint("team_id").references_table("teams", "id")

    db.schema().create_table("members", members)
    with pytest.raises(DatabaseError):
        db.table("members").insert({"team_id": 42})


def test_composite_primary_and_unique(db):
    def build(t):
        t.bigint("user_id")
        t.bigint("role_id")
        t.primary(["user_id", "role_id"])
        t.unique(["role_id", "user_id"])

    db.schema().create_table("user_roles", build)
    db.table("user_roles").insert({"user_id": 1, "role_id": 2})
    with pytest.raises(DatabaseError):
        db.table("user_roles").insert({"user_id": 1, "role_id": 2})


def test_column_fluent_attributes_readable_and_callable():
    column = Column("name", "string")
    assert bool(column.nullable) is True
    assert column.nullable == True  # noqa: E712 - callable-bool contract
    assert column.default == None  # noqa: E711
    returned = column.nullable(False).unique().default("x").index()
    assert returned is column
    assert bool(column.nullable) is False
    assert bool(column.unique) is True
    assert bool(column.index) is True
    assert column.default == "x"
