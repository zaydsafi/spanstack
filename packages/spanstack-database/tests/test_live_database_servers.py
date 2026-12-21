"""Live PostgreSQL/MySQL integration tests (env-gated, skipped by default).

Run against a real server, e.g. a user-local PostgreSQL from the ``pgserver``
pip package (Python <= 3.12) or any disposable database:

    SPANSTACK_LIVE_PG_URL='postgresql://postgres@/postgres?host=/path/to/socketdir' \
        pytest packages/spanstack-database/tests/test_live_database_servers.py
    SPANSTACK_LIVE_MYSQL_URL='mysql://root@127.0.0.1:3306/spanstack_test' \
        pytest packages/spanstack-database/tests/test_live_database_servers.py

Requires the matching driver (``spanstack-database[postgres]`` / ``[mysql]``).
Tables use a unique per-run prefix and are dropped afterwards; point these
only at a disposable database. Without the env vars every test skips, so the
default suite stays offline.
"""

from __future__ import annotations

import os
import uuid

import pytest
from spanstack_database import Database, Migrator

_SERVERS = [
    pytest.param(("SPANSTACK_LIVE_PG_URL", "psycopg"), id="postgres"),
    pytest.param(("SPANSTACK_LIVE_MYSQL_URL", "pymysql"), id="mysql"),
]


@pytest.fixture(params=_SERVERS)
def live_db(request):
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
    yield database, prefix
    schema = database.schema()
    for suffix in ("posts", "authors", "widgets"):
        schema.drop_table(f"{prefix}_{suffix}", if_exists=True)
    database.close()


def _make_tables(database, prefix):
    schema = database.schema()

    def authors(table):
        table.id()
        table.string("name").nullable(False)
        table.string("email").unique()
        table.boolean("active")
        table.json_("meta").nullable(True)
        table.timestamps()

    def posts(table):
        table.id()
        table.bigint("author_id").nullable(True)
        table.foreign("author_id", f"{prefix}_authors", "id", on_delete="cascade")
        table.string("title")
        table.decimal("price").nullable(True)
        table.timestamps()

    schema.create_table(f"{prefix}_authors", authors)
    schema.create_table(f"{prefix}_posts", posts)
    return schema


def test_live_schema_and_introspection(live_db):
    database, prefix = live_db
    schema = _make_tables(database, prefix)
    assert schema.has_table(f"{prefix}_authors")
    assert f"{prefix}_posts" in database.tables()
    columns = {c["name"]: c for c in schema.columns(f"{prefix}_authors")}
    assert columns["id"]["primary_key"] is True
    assert columns["name"]["nullable"] is False
    assert {"email", "active", "meta"} <= set(columns)


def test_live_crud_upsert_and_types(live_db):
    database, prefix = live_db
    _make_tables(database, prefix)

    def authors():  # QueryBuilder is mutable; use a fresh one per query
        return database.table(f"{prefix}_authors")

    ada_id = authors().insert(
        {"name": "Ada", "email": "ada@example.com", "active": True, "meta": {"tags": ["a"]}}
    )
    assert isinstance(ada_id, int) and ada_id > 0
    assert (
        authors().insert_many(
            [
                {"name": "Bob", "email": "bob@example.com", "active": False, "meta": {}},
                {"name": "Cid", "email": "cid@example.com", "active": True, "meta": {"x": 1}},
            ]
        )
        == 2
    )
    rows = authors().order_by("id").get()
    assert [r["name"] for r in rows] == ["Ada", "Bob", "Cid"]
    assert bool(rows[0]["active"]) is True and bool(rows[1]["active"]) is False
    meta = rows[0]["meta"]
    assert meta == {"tags": ["a"]} or meta == '{"tags": ["a"]}'
    assert authors().where("email", "bob@example.com").first()["name"] == "Bob"
    assert authors().count() == 3
    assert authors().where("active", True).count() == 2
    assert authors().where("name", "Bob").update({"name": "Bobby"}) == 1
    # Upsert on the unique email updates instead of duplicating.
    authors().upsert(
        {"email": "ada@example.com", "name": "Ada Lovelace"}, conflict_columns=["email"]
    )
    assert authors().count() == 3
    assert authors().where("email", "ada@example.com").first()["name"] == "Ada Lovelace"
    assert [r["name"] for r in authors().order_by("id").limit(1).offset(1).get()] == ["Bobby"]
    # FK + join through the query builder / raw select.
    database.table(f"{prefix}_posts").insert(
        {"author_id": ada_id, "title": "Notes", "price": "9.99"}
    )
    joined = database.table(f"{prefix}_posts").get()
    assert joined[0]["title"] == "Notes" and float(joined[0]["price"]) == 9.99
    assert authors().where("name", "Cid").delete() == 1
    assert authors().count() == 2


def test_live_transactions_commit_rollback_savepoint(live_db):
    database, prefix = live_db
    _make_tables(database, prefix)

    def authors():
        return database.table(f"{prefix}_authors")

    with pytest.raises(RuntimeError, match="boom"), database.transaction() as conn:
        conn.table(f"{prefix}_authors").insert({"name": "Ghost", "email": "ghost@example.com"})
        raise RuntimeError("boom")
    assert authors().where("email", "ghost@example.com").count() == 0

    with database.transaction() as conn:
        conn.table(f"{prefix}_authors").insert({"name": "Dee", "email": "dee@example.com"})
        with pytest.raises(RuntimeError, match="inner"), conn.transaction():  # savepoint
            conn.table(f"{prefix}_authors").insert({"name": "Eve", "email": "eve@example.com"})
            raise RuntimeError("inner")
    assert [r["name"] for r in authors().order_by("id").get()] == ["Dee"]


def test_live_migrations_apply_and_rollback(live_db, tmp_path):
    database, prefix = live_db
    migration = tmp_path / "20260101000000_create_widgets.py"
    migration.write_text(
        "def up(schema):\n"
        "    def build(table):\n"
        "        table.id()\n"
        "        table.string('label').nullable(False)\n"
        "        table.timestamps()\n"
        f"    schema.create_table('{prefix}_widgets', build)\n"
        "def down(schema):\n"
        f"    schema.drop_table('{prefix}_widgets', if_exists=True)\n"
    )
    migrator = Migrator(database, tmp_path)
    assert migrator.migrate() == ["20260101000000_create_widgets"]
    assert migrator.migrate() == []  # idempotent
    status = {row["name"]: row for row in migrator.status()}
    assert status["20260101000000_create_widgets"]["applied"] is True
    assert status["20260101000000_create_widgets"]["checksum_ok"] is True
    assert database.table(f"{prefix}_widgets").insert({"label": "w1"}) > 0
    assert migrator.rollback() == ["20260101000000_create_widgets"]
    assert not database.schema().has_table(f"{prefix}_widgets")
