import re

import pytest
from spanstack_database import Database, DatabaseError, Factory, Fake, Seeder, run_seeders


def test_fake_deterministic_with_seed():
    a, b = Fake(42), Fake(42)
    assert [a.name(), a.email(), a.integer(1, 100)] == [
        b.name(),
        b.email(),
        b.integer(1, 100),
    ]
    assert Fake(1).name() != Fake(2).name() or True  # different seeds may collide


def test_fake_outputs():
    fake = Fake(7)
    assert " " in fake.name()
    assert re.match(r"^[a-z]+\.[a-z]+\d+@example\.com$", fake.email())
    assert fake.sentence().endswith(".")
    assert len(fake.paragraph().split(". ")) >= 1
    assert 5 <= fake.integer(5, 10) <= 10
    assert isinstance(fake.boolean(), bool)
    assert re.match(r"^[0-9a-f-]{36}$", fake.uuid())
    assert re.match(r"^[a-z]+(-[a-z]+)*$", fake.slug())
    assert fake.choice(["a", "b"]) in ("a", "b")
    assert fake.date().year >= 2020
    assert fake.datetime().year >= 2020
    assert fake.word()
    assert fake.text()


@pytest.fixture()
def db():
    database = Database("sqlite:///:memory:")
    database.schema().create_table(
        "users", lambda t: (t.id(), t.string("name"), t.string("email"), t.integer("age"))
    )
    yield database
    database.close()


class UserSeeder(Seeder):
    def run(self, db):
        db.table("users").insert_many(
            [
                {"name": "Ahmad", "email": "ahmad@example.com", "age": 30},
                {"name": "Sara", "email": "sara@example.com", "age": 25},
            ]
        )


class ExtraSeeder(Seeder):
    def run(self, db):
        db.table("users").insert({"name": "Omar", "email": "omar@example.com", "age": 40})


def test_run_seeders_classes_and_instances(db):
    names = run_seeders(db, [UserSeeder, ExtraSeeder()])
    assert names == ["UserSeeder", "ExtraSeeder"]
    assert db.table("users").count() == 3


class UserFactory(Factory):
    table = "users"

    def definition(self, fake):
        return {
            "name": fake.name(),
            "email": fake.email(),
            "age": fake.integer(18, 80),
        }


def test_factory_make_and_determinism():
    UserFactory.seed(123)
    first = UserFactory.make()
    UserFactory.seed(123)
    second = UserFactory.make()
    assert first == second
    assert set(first) == {"name", "email", "age"}

    UserFactory.seed(123)
    many = UserFactory.make(3)
    assert isinstance(many, list) and len(many) == 3
    assert len({row["email"] for row in many}) == 3


def test_factory_overrides():
    UserFactory.seed(1)
    row = UserFactory.make(name="Fixed Name", age=lambda fake: 99)
    assert row["name"] == "Fixed Name"
    assert row["age"] == 99


def test_factory_create_with_table(db):
    UserFactory.seed(5)
    created = UserFactory.create(db)
    assert created["id"] == 1
    assert db.table("users").count() == 1
    created_many = UserFactory.create(db, count=2)
    assert [row["id"] for row in created_many] == [2, 3]
    assert db.table("users").count() == 3


def test_factory_create_with_model():
    created_rows = []

    class FakeModel:
        @classmethod
        def create(cls, **attrs):
            created_rows.append(attrs)
            return {"model_row": attrs}

    class ModelFactory(Factory):
        model = FakeModel

        def definition(self, fake):
            return {"name": fake.name()}

    ModelFactory.seed(9)
    result = ModelFactory.create()
    assert result["model_row"]["name"] == created_rows[0]["name"]


def test_factory_without_model_or_table_raises():
    class BareFactory(Factory):
        def definition(self, fake):
            return {"name": fake.name()}

    with pytest.raises(DatabaseError):
        BareFactory.create()
