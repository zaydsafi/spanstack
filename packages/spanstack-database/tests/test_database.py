import asyncio
import sqlite3

import pytest
from spanstack_database import Database, DatabaseError, retry_on_locked


@pytest.fixture()
def db():
    database = Database("sqlite:///:memory:")
    database.schema().create_table("users", lambda t: (t.id(), t.string("name"), t.integer("age")))
    yield database
    database.close()


def test_config_shapes(tmp_path):
    by_dict = Database({"driver": "sqlite", "database": ":memory:"})
    assert by_dict.ping()
    by_dict.close()

    by_connections = Database(
        {
            "default": "main",
            "connections": {
                "main": {"driver": "sqlite", "database": str(tmp_path / "a.db")},
            },
        }
    )
    assert by_connections.ping("main")
    by_connections.close()

    with pytest.raises(DatabaseError):
        Database({"nonsense": True})
    with pytest.raises(DatabaseError):
        Database({"default": "missing", "connections": {"main": {"driver": "sqlite"}}})


def test_from_env(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite:///:memory:")
    database = Database.from_env()
    assert database.ping()
    database.close()
    monkeypatch.delenv("DATABASE_URL")
    with pytest.raises(DatabaseError):
        Database.from_env()


def test_manager_execute_select_scalar(db):
    db.execute("INSERT INTO users (name, age) VALUES (?, ?)", ("Ahmad", 30))
    assert db.select("SELECT name FROM users") == [{"name": "Ahmad"}]
    assert db.select_one("SELECT name FROM users WHERE age > ?", (100,)) is None
    assert db.scalar("SELECT COUNT(*) FROM users") == 1
    assert db.tables() == ["users"]
    assert db.ping() is True


def test_connection_context_manager_and_query_log(db):
    with db.connection() as conn:
        conn.table("users").insert({"name": "Sara", "age": 25})
        assert conn.query_count >= 1
        assert any("INSERT" in sql for sql in conn.query_log)
        conn.reset_query_log()
        assert conn.query_count == 0
        assert conn.query_log == []
        assert conn.fetch_value("SELECT COUNT(*) FROM users") == 1
        assert conn.last_insert_id() == 1
    with pytest.raises(DatabaseError):
        conn.execute("SELECT 1")  # closed checkout


def test_held_memory_connection_shares_data(db):
    held = db.connection()
    try:
        held.table("users").insert({"name": "Held", "age": 1})
        # Manager queries see the same in-memory database (shared raw conn).
        assert db.table("users").count() == 1
        db.table("users").insert({"name": "Manager", "age": 2})
        assert held.table("users").count() == 2
    finally:
        held.close()


def test_transaction_commit_and_rollback(db):
    with db.transaction() as conn:
        conn.table("users").insert({"name": "Committed", "age": 1})
    assert db.table("users").count() == 1

    with pytest.raises(RuntimeError), db.transaction() as conn:
        conn.table("users").insert({"name": "RolledBack", "age": 2})
        raise RuntimeError("boom")
    assert db.table("users").count() == 1


def test_nested_transaction_savepoint_partial_rollback(db):
    conn = db.connection()
    try:
        with conn.transaction():
            conn.table("users").insert({"name": "Outer", "age": 1})
            with pytest.raises(ValueError), conn.transaction():
                conn.table("users").insert({"name": "Inner", "age": 2})
                raise ValueError("inner fails")
            conn.table("users").insert({"name": "After", "age": 3})
    finally:
        conn.close()
    names = [r["name"] for r in db.table("users").order_by("id").get()]
    assert names == ["Outer", "After"]


def test_begin_commit_rollback_manual(db):
    conn = db.connection()
    try:
        conn.begin()
        conn.table("users").insert({"name": "Manual", "age": 1})
        conn.rollback()
        assert conn.table("users").count() == 0
        conn.begin()
        conn.table("users").insert({"name": "Manual2", "age": 2})
        conn.commit()
        assert conn.table("users").count() == 1
    finally:
        conn.close()


def test_async_transaction(db):
    async def run():
        conn = db.connection()
        try:
            async with conn.atransaction():
                conn.table("users").insert({"name": "Async", "age": 1})
            with pytest.raises(RuntimeError):
                async with conn.atransaction():
                    conn.table("users").insert({"name": "AsyncRollback", "age": 2})
                    raise RuntimeError("boom")
        finally:
            conn.close()

    asyncio.run(run())
    assert [r["name"] for r in db.table("users").get()] == ["Async"]


def test_retry_on_locked_succeeds_after_retries():
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise sqlite3.OperationalError("database is locked")
        return "ok"

    assert retry_on_locked(flaky, attempts=5, base_delay=0.001) == "ok"
    assert calls["n"] == 3


def test_retry_on_locked_exhausts_and_reraises():
    def always_locked():
        raise sqlite3.OperationalError("database table is locked")

    with pytest.raises(sqlite3.OperationalError):
        retry_on_locked(always_locked, attempts=3, base_delay=0.001)


def test_retry_on_locked_does_not_retry_other_errors():
    calls = {"n": 0}

    def broken():
        calls["n"] += 1
        raise ValueError("nope")

    with pytest.raises(ValueError):
        retry_on_locked(broken, attempts=5, base_delay=0.001)
    assert calls["n"] == 1


def test_default_registry(db):
    Database.clear_default()
    assert Database.default() is None
    db.set_as_default()
    assert Database.default() is db
    other = Database("sqlite:///:memory:")
    Database.set_default(other)
    assert Database.default() is other
    Database.clear_default()
    other.close()


def test_read_write_routing(tmp_path):
    primary = str(tmp_path / "primary.db")
    replica = str(tmp_path / "replica.db")
    db = Database(
        {
            "default": "main",
            "connections": {
                "main": {"driver": "sqlite", "database": primary},
                "replica1": {"driver": "sqlite", "database": replica},
            },
            "read": ["replica1"],
            "write": "main",
        }
    )
    try:
        # Schema goes to the write connection; create it on the replica too.
        db.schema().create_table("users", lambda t: (t.id(), t.string("name")))
        db.schema("replica1").create_table("users", lambda t: (t.id(), t.string("name")))
        # Seed the replica with a marker row only it has.
        with db.connection("replica1") as conn:
            conn.table("users").insert({"name": "from-replica"})

        # Writes land on the primary...
        db.table("users").insert({"name": "from-primary"})
        with db.connection("main") as conn:
            assert [r["name"] for r in conn.table("users").get()] == ["from-primary"]

        # ...while builder reads and manager selects hit the replica.
        assert [r["name"] for r in db.table("users").get()] == ["from-replica"]
        assert db.select("SELECT name FROM users") == [{"name": "from-replica"}]
        assert db.table("users").count() == 1
    finally:
        db.close()


def test_read_round_robin(tmp_path):
    config = {
        "default": "main",
        "connections": {
            "main": {"driver": "sqlite", "database": str(tmp_path / "main.db")},
            "r1": {"driver": "sqlite", "database": str(tmp_path / "r1.db")},
            "r2": {"driver": "sqlite", "database": str(tmp_path / "r2.db")},
        },
        "read": ["r1", "r2"],
        "write": "main",
    }
    db = Database(config)
    try:
        names = []
        for _ in range(4):
            with db.connection(purpose="read") as conn:
                names.append(conn.name)
        assert names == ["r1", "r2", "r1", "r2"]
        with db.connection(purpose="write") as conn:
            assert conn.name == "main"
    finally:
        db.close()


def test_pool_checkout_timeout(tmp_path):
    db = Database(
        {
            "driver": "sqlite",
            "database": str(tmp_path / "pooled.db"),
            "pool_size": 1,
            "pool_timeout": 0.2,
        }
    )
    try:
        held = db.connection()
        try:
            with pytest.raises(DatabaseError, match="Timed out"):
                db.connection()
        finally:
            held.close()
        with db.connection() as conn:  # released back to the pool
            assert conn.ping()
    finally:
        db.close()


def test_pool_health_check_reconnects(tmp_path):
    db = Database({"driver": "sqlite", "database": str(tmp_path / "health.db"), "pool_size": 1})
    try:
        db.schema().create_table("t", lambda t: t.id())
        conn = db.connection()
        conn.raw.close()  # simulate a dead pooled connection
        conn.close()  # returns the corpse to the pool
        with db.connection() as fresh:  # checkout health check replaces it
            assert fresh.ping()
            assert fresh.fetch_value("SELECT COUNT(*) FROM t") == 0
    finally:
        db.close()


def test_file_database_wal_and_persistence(tmp_path):
    path = str(tmp_path / "persist.db")
    db = Database(f"sqlite:///{path}")
    db.schema().create_table("notes", lambda t: (t.id(), t.string("body")))
    db.table("notes").insert({"body": "hello"})
    with db.connection() as conn:
        assert conn.fetch_value("PRAGMA journal_mode") == "wal"
        assert conn.fetch_value("PRAGMA foreign_keys") == 1
    db.close()

    reopened = Database({"driver": "sqlite", "database": path})
    try:
        assert reopened.table("notes").first()["body"] == "hello"
    finally:
        reopened.close()
