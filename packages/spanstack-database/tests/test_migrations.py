import re

import pytest
from spanstack_database import Database, DatabaseError, Migrator, make_migration

CREATE_USERS = """
from spanstack_database import Migration


class CreateUsers(Migration):
    def up(self, schema):
        def build(t):
            t.id()
            t.string("name")
            t.timestamps()

        schema.create_table("users", build)

    def down(self, schema):
        schema.drop_table("users", if_exists=True)
"""

CREATE_POSTS_FUNCTIONS = """
def up(schema):
    def build(t):
        t.id()
        t.bigint("user_id")
        t.string("title")

    schema.create_table("posts", build)


def down(schema):
    schema.drop_table("posts", if_exists=True)
"""

ADD_AGE = """
from spanstack_database import Column, Migration


class AddAgeToUsers(Migration):
    def up(self, schema):
        schema.add_column("users", Column("age", "integer", default=0))

    def down(self, schema):
        schema.drop_column("users", "age")
"""


@pytest.fixture()
def env(tmp_path):
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "2026_12_21_000001_create_users.py").write_text(CREATE_USERS)
    (migrations / "2026_12_21_000002_create_posts.py").write_text(CREATE_POSTS_FUNCTIONS)
    db = Database("sqlite:///:memory:")
    yield db, migrations
    db.close()


def test_migrate_applies_in_order_with_batch(env):
    db, migrations = env
    migrator = Migrator(db, migrations)
    assert migrator.pending() == [
        "2026_12_21_000001_create_users",
        "2026_12_21_000002_create_posts",
    ]
    applied = migrator.migrate()
    assert applied == [
        "2026_12_21_000001_create_users",
        "2026_12_21_000002_create_posts",
    ]
    assert set(db.tables()) == {"users", "posts", "spanstack_migrations"}
    assert migrator.pending() == []
    assert migrator.migrate() == []  # nothing left to do
    status = migrator.status()
    assert all(s["applied"] and s["checksum_ok"] for s in status)
    assert {s["batch"] for s in status} == {1}


def test_second_batch_and_rollback_last_batch(env):
    db, migrations = env
    migrator = Migrator(db, migrations)
    migrator.migrate()
    (migrations / "2026_12_21_000003_add_age_to_users.py").write_text(ADD_AGE)
    assert migrator.migrate() == ["2026_12_21_000003_add_age_to_users"]
    assert db.schema().has_column("users", "age")
    status = {s["name"]: s for s in migrator.status()}
    assert status["2026_12_21_000003_add_age_to_users"]["batch"] == 2

    rolled = migrator.rollback()  # last batch only
    assert rolled == ["2026_12_21_000003_add_age_to_users"]
    assert not db.schema().has_column("users", "age")
    assert db.schema().has_table("users")

    rolled = migrator.rollback()  # now batch 1, reverse order
    assert rolled == [
        "2026_12_21_000002_create_posts",
        "2026_12_21_000001_create_users",
    ]
    assert db.tables() == ["spanstack_migrations"]
    assert migrator.rollback() == []


def test_rollback_steps(env):
    db, migrations = env
    migrator = Migrator(db, migrations)
    migrator.migrate()
    rolled = migrator.rollback(steps=1)
    assert rolled == ["2026_12_21_000002_create_posts"]
    assert db.schema().has_table("users")
    assert not db.schema().has_table("posts")


def test_checksum_drift_detected(env):
    db, migrations = env
    migrator = Migrator(db, migrations)
    migrator.migrate()
    target = migrations / "2026_12_21_000001_create_users.py"
    target.write_text(target.read_text() + "\n# edited after applying\n")
    status = {s["name"]: s for s in migrator.status()}
    assert status["2026_12_21_000001_create_users"]["checksum_ok"] is False
    assert status["2026_12_21_000002_create_posts"]["checksum_ok"] is True
    migrator.migrate()
    assert any("drift" in w for w in migrator.warnings)


def test_fresh_requires_force_and_rebuilds(env):
    db, migrations = env
    migrator = Migrator(db, migrations)
    migrator.migrate()
    db.table("users").insert({"name": "Ahmad"})
    with pytest.raises(DatabaseError, match="force=True"):
        migrator.fresh()
    applied = migrator.fresh(force=True)
    assert len(applied) == 2
    assert db.table("users").count() == 0
    assert set(db.tables()) == {"users", "posts", "spanstack_migrations"}


def test_make_migration_creates_sequential_files(tmp_path):
    first = make_migration("create users table", tmp_path)
    second = make_migration("create posts", tmp_path)
    assert re.match(r"\d{4}_\d{2}_\d{2}_000001_create_users_table\.py$", first.name)
    assert re.match(r"\d{4}_\d{2}_\d{2}_000002_create_posts\.py$", second.name)
    content = first.read_text()
    assert "class CreateUsersTable(Migration)" in content
    assert 'schema.create_table("users"' in content

    # The generated migration actually runs.
    db = Database("sqlite:///:memory:")
    try:
        applied = Migrator(db, tmp_path).migrate()
        assert len(applied) == 2
        assert db.schema().has_table("users")
        assert db.schema().has_table("posts")
    finally:
        db.close()
