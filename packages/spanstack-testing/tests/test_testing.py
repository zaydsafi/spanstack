import json
import sqlite3
from dataclasses import dataclass
from datetime import date

import pytest
from spanstack_testing import (
    Factory,
    FakerLite,
    RefreshDatabase,
    assert_header,
    assert_json_contains,
    assert_json_equals,
    assert_snapshot,
    assert_status,
    assert_text_contains,
    refresh_database,
    sqlite_memory,
    transaction_rollback,
)

# -- FakerLite ---------------------------------------------------------------


def test_faker_seeded_is_deterministic():
    first = FakerLite(seed=42)
    second = FakerLite(seed=42)
    assert [first.name() for _ in range(3)] == [second.name() for _ in range(3)]
    assert FakerLite(seed=1).email() == FakerLite(seed=1).email()
    assert FakerLite(seed=1).uuid4() == FakerLite(seed=1).uuid4()
    assert FakerLite(seed=1).uuid4() != FakerLite(seed=2).uuid4()
    fake = FakerLite(seed=7)
    fake.name()
    fake.seed(7)
    assert fake.name() == FakerLite(seed=7).name()


def test_faker_values_are_sane():
    fake = FakerLite(seed=3)
    assert "@example.test" in fake.email()
    assert fake.email("example.com").endswith("@example.com")
    assert fake.sentence().endswith(".")
    assert len(fake.words(4)) == 4
    assert "-" in fake.slug(3)
    assert 5 <= fake.integer(5, 6) <= 6
    assert fake.uuid4().version == 4
    picked = fake.date_between(date(2026, 1, 1), date(2026, 1, 31))
    assert date(2026, 1, 1) <= picked <= date(2026, 1, 31)
    assert fake.date(days_ago=0) == date.today()
    assert fake.datetime(days_ago=0).date() == date.today()
    with pytest.raises(ValueError):
        fake.integer(10, 1)
    with pytest.raises(ValueError):
        fake.choice([])


# -- Factory -----------------------------------------------------------------


@dataclass
class User:
    name: str
    email: str
    is_admin: bool = False


class UserFactory(Factory):
    model = User
    states = {"admin": {"is_admin": True}, "named": lambda f: {"name": "State Name"}}

    def definition(self):
        number = self.next_sequence()
        return {"name": self.faker.name(), "email": f"user{number}@example.test"}


def test_factory_make_sequences_and_overrides():
    factory = UserFactory(faker=FakerLite(seed=1))
    one, two = factory.make(), factory.make(name="Override")
    assert (one.email, two.email) == ("user1@example.test", "user2@example.test")
    assert two.name == "Override"
    assert one.is_admin is False
    assert len(factory.make_many(3)) == 3
    assert factory.make_many(0) == []


def test_factory_states_chain_and_unknown_state():
    factory = UserFactory()
    admin = factory.state("admin").make()
    assert admin.is_admin is True
    assert factory.make().is_admin is False  # clone did not mutate the base
    assert factory.state("named").state("admin").make().name == "State Name"
    with pytest.raises(KeyError):
        factory.state("bogus")


def test_factory_create_requires_and_uses_persist_callback():
    with pytest.raises(RuntimeError, match="persistence callback"):
        UserFactory().create()
    stored = []
    factory = UserFactory(persist=lambda user: stored.append(user))
    user = factory.create()  # callback returns None -> instance is the result
    assert stored == [user]
    returning = UserFactory(persist=lambda user: {"saved": user.email})
    assert returning.create()["saved"].endswith("@example.test")
    assert len(factory.create_many(2)) == 2
    assert len(stored) == 3


def test_factory_dict_model_and_lazy_values():
    class DictFactory(Factory):
        def definition(self):
            return {"token": lambda: "lazy-value", "n": self.next_sequence("n", start=10)}

    factory = DictFactory()
    assert factory.make() == {"token": "lazy-value", "n": 10}
    assert factory.make()["n"] == 11
    # Overrides are literal, even when callable.
    assert callable(factory.make(token=lambda: "x")["token"])


# -- Snapshots ---------------------------------------------------------------


def test_snapshot_json_update_then_match(tmp_path):
    payload = {"b": 2, "a": [1, {"nested": True}]}
    path = assert_snapshot(payload, "user response", snapshot_dir=tmp_path, update=True)
    assert path.name == "user_response.snap.json"
    assert json.loads(path.read_text()) == payload
    assert_snapshot(payload, "user response", snapshot_dir=tmp_path)  # matches
    with pytest.raises(AssertionError, match="mismatch"):
        assert_snapshot({"a": []}, "user response", snapshot_dir=tmp_path)


def test_snapshot_missing_fails_and_env_var_updates(tmp_path, monkeypatch):
    with pytest.raises(AssertionError, match="does not exist"):
        assert_snapshot("hello", "greeting", snapshot_dir=tmp_path)
    monkeypatch.setenv("SPANSTACK_UPDATE_SNAPSHOTS", "1")
    path = assert_snapshot("hello", "greeting", snapshot_dir=tmp_path)
    assert path.read_text() == "hello\n"
    monkeypatch.delenv("SPANSTACK_UPDATE_SNAPSHOTS")
    assert_snapshot("hello", "greeting", snapshot_dir=tmp_path)


# -- Database helpers ----------------------------------------------------------

SCHEMA = "CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)"


def test_sqlite_memory_and_refresh():
    with sqlite_memory(SCHEMA) as db:
        db.execute("INSERT INTO users (name) VALUES ('a')")
        db.commit()
        assert db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
        refresh_database(db, SCHEMA)
        assert db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0


def test_transaction_rollback_discards_writes():
    with sqlite_memory(SCHEMA) as db:
        with transaction_rollback(db):
            db.execute("INSERT INTO users (name) VALUES ('temp')")
            assert db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0


def test_transaction_rollback_nests_in_open_transaction():
    connection = sqlite3.connect(":memory:")
    connection.execute(SCHEMA)
    connection.execute("INSERT INTO users (name) VALUES ('kept')")  # opens a transaction
    with transaction_rollback(connection):
        connection.execute("INSERT INTO users (name) VALUES ('temp')")
    names = [row[0] for row in connection.execute("SELECT name FROM users")]
    assert names == ["kept"]
    connection.rollback()
    connection.close()


def test_refresh_database_context_manager():
    with RefreshDatabase(SCHEMA) as db:
        db.execute("INSERT INTO users (name) VALUES ('a')")
        db.commit()
        assert db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
    # Own connection was closed on exit.
    with pytest.raises(sqlite3.ProgrammingError):
        db.execute("SELECT 1")


# -- Response assertions -------------------------------------------------------


class FakeResponse:
    def __init__(self, status_code=200, payload=None, headers=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}
        self.text = text or (json.dumps(payload) if payload is not None else "")

    def json(self):
        return self._payload


def test_response_assertions_pass():
    response = FakeResponse(
        201, {"user": {"id": 1, "name": "A", "tags": ["x", "y"]}}, {"X-Total": "3"}
    )
    assert_status(response, 201)
    assert_json_contains(response, {"user": {"id": 1, "tags": ["x"]}})
    assert_header(response, "x-total", "3")
    assert_text_contains(response, '"id": 1')
    assert_json_equals(FakeResponse(200, {"a": 1}), {"a": 1})


def test_response_assertions_fail_with_detail():
    response = FakeResponse(404, {"error": "nope"})
    with pytest.raises(AssertionError, match="expected status 200, got 404"):
        assert_status(response, 200)
    with pytest.raises(AssertionError, match="missing key"):
        assert_json_contains(response, {"user": {}})
    with pytest.raises(AssertionError, match=r"\$\.error"):
        assert_json_contains(response, {"error": "other"})
    with pytest.raises(AssertionError, match="missing response header"):
        assert_header(response, "x-absent")


def test_response_assertions_duck_typed_variants():
    class Bare:
        status = 200
        body = b'{"ok": true}'
        headers = {"Content-Type": "application/json"}

    assert_status(Bare(), 200)
    assert_json_contains(Bare(), {"ok": True})
    assert_header(Bare(), "content-type")


def test_testclient_reexported_from_spanstack_http():
    from spanstack_http import TestClient as HttpTestClient
    from spanstack_testing import TestClient

    assert TestClient is HttpTestClient

    async def app(scope, receive, send):
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": b'{"hello": "world"}'})

    response = TestClient(app).get("/")
    assert_status(response, 200)
    assert_json_contains(response, {"hello": "world"})
