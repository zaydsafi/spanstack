"""Seeders, factories, and a deterministic fake-data generator."""

from __future__ import annotations

import random
import re
import uuid as uuid_module
from datetime import UTC, date, datetime, timedelta
from typing import Any

from .errors import DatabaseError

_FIRST_NAMES = [
    "Ahmad",
    "Fatima",
    "Omar",
    "Layla",
    "Yusuf",
    "Maryam",
    "Ali",
    "Sara",
    "Hassan",
    "Noor",
    "James",
    "Emma",
    "Liam",
    "Olivia",
    "Noah",
    "Ava",
    "Lucas",
    "Mia",
    "Ethan",
    "Zoe",
    "Karim",
    "Aisha",
    "Bilal",
    "Hana",
]
_LAST_NAMES = [
    "Safi",
    "Ahmadi",
    "Karimi",
    "Rahimi",
    "Hosseini",
    "Smith",
    "Johnson",
    "Brown",
    "Taylor",
    "Miller",
    "Davis",
    "Garcia",
    "Wilson",
    "Moore",
    "Anderson",
    "Thomas",
    "Jackson",
    "White",
    "Harris",
    "Martin",
]
_WORDS = [
    "amber",
    "bridge",
    "cedar",
    "delta",
    "ember",
    "falcon",
    "garden",
    "harbor",
    "island",
    "juniper",
    "kindle",
    "lantern",
    "meadow",
    "nectar",
    "ocean",
    "prairie",
    "quartz",
    "river",
    "summit",
    "timber",
    "urban",
    "valley",
    "willow",
    "xenon",
    "yellow",
    "zephyr",
    "atlas",
    "breeze",
    "cobalt",
    "drift",
    "echo",
    "flint",
    "grove",
    "haven",
    "iris",
    "jade",
]


class Fake:
    """Small deterministic fake-data generator (seeded via random.Random)."""

    def __init__(self, seed: int | None = None) -> None:
        self._random = random.Random(seed)

    def seed(self, seed: int) -> Fake:
        self._random.seed(seed)
        return self

    def first_name(self) -> str:
        return self._random.choice(_FIRST_NAMES)

    def last_name(self) -> str:
        return self._random.choice(_LAST_NAMES)

    def name(self) -> str:
        return f"{self.first_name()} {self.last_name()}"

    def email(self) -> str:
        first = self.first_name().lower()
        last = self.last_name().lower()
        number = self._random.randint(1, 9999)
        return f"{first}.{last}{number}@example.com"

    def word(self) -> str:
        return self._random.choice(_WORDS)

    def sentence(self, words: int = 6) -> str:
        text = " ".join(self.word() for _ in range(max(1, words)))
        return text.capitalize() + "."

    def paragraph(self, sentences: int = 3) -> str:
        return " ".join(
            self.sentence(self._random.randint(4, 10)) for _ in range(max(1, sentences))
        )

    def text(self, words: int = 12) -> str:
        return " ".join(self.word() for _ in range(max(1, words)))

    def integer(self, minimum: int = 0, maximum: int = 1000) -> int:
        return self._random.randint(minimum, maximum)

    def boolean(self) -> bool:
        return self._random.random() < 0.5

    def uuid(self) -> str:
        return str(uuid_module.UUID(int=self._random.getrandbits(128), version=4))

    def slug(self, words: int = 3) -> str:
        raw = "-".join(self.word() for _ in range(max(1, words)))
        return re.sub(r"[^a-z0-9-]+", "-", raw.lower()).strip("-")

    def date(self) -> date:
        base = date(2020, 1, 1)
        return base + timedelta(days=self._random.randint(0, 3650))

    def datetime(self) -> datetime:
        base = datetime(2020, 1, 1, tzinfo=UTC)
        return base + timedelta(
            days=self._random.randint(0, 3650),
            seconds=self._random.randint(0, 86399),
        )

    def choice(self, seq: Any) -> Any:
        return self._random.choice(list(seq))


class Seeder:
    """Base class for seeders; override run(db)."""

    def run(self, db: Any) -> None:
        raise NotImplementedError


def run_seeders(db: Any, seeders: list[Any]) -> list[str]:
    """Run seeder classes or instances in order; returns their names."""
    names: list[str] = []
    for seeder in seeders:
        instance = seeder() if isinstance(seeder, type) else seeder
        run = getattr(instance, "run", None)
        if not callable(run):
            raise DatabaseError(f"Seeder {seeder!r} has no run(db) method")
        run(db)
        names.append(type(instance).__name__)
    return names


class Factory:
    """Model/table factory.

    Subclass and override ``definition(fake) -> dict``. Set ``model`` to a
    model class with a ``create(**attrs)`` classmethod, or ``table`` to a
    table name for direct inserts. ``make``/``create``/``seed`` work on the
    class or an instance.
    """

    model: Any = None
    table: str | None = None
    _fake: Fake | None = None

    def definition(self, fake: Fake) -> dict[str, Any]:
        return {}

    @classmethod
    def seed(cls, seed: int) -> None:
        """Reset this factory's fake generator to a deterministic seed."""
        cls._fake = Fake(seed)

    @classmethod
    def _get_fake(cls) -> Fake:
        # Each subclass keeps its own generator (not shared via the base).
        fake = cls.__dict__.get("_fake")
        if fake is None:
            fake = Fake()
            cls._fake = fake
        return fake

    @classmethod
    def _build(cls, overrides: dict[str, Any]) -> dict[str, Any]:
        fake = cls._get_fake()
        attrs = dict(cls().definition(fake))
        for key, value in overrides.items():
            attrs[key] = value(fake) if callable(value) else value
        return attrs

    @classmethod
    def make(cls, count: int = 1, **overrides: Any) -> dict[str, Any] | list[dict[str, Any]]:
        """Build attribute dict(s) without touching the database."""
        if count < 1:
            raise DatabaseError("count must be >= 1")
        built = [cls._build(overrides) for _ in range(count)]
        return built[0] if count == 1 else built

    @classmethod
    def create(cls, db_or_model: Any = None, count: int = 1, **overrides: Any) -> Any:
        """Build and persist; returns the created model(s) or row dict(s)."""
        if count < 1:
            raise DatabaseError("count must be >= 1")
        model = cls.model
        db = db_or_model
        if model is None and db_or_model is not None and isinstance(db_or_model, type):
            model = db_or_model
            db = None
        results: list[Any] = []
        for _ in range(count):
            attrs = cls._build(overrides)
            if model is not None:
                results.append(model.create(**attrs))
            elif cls.table:
                if db is None:
                    raise DatabaseError(
                        f"{cls.__name__}.create() needs a database when using table="
                    )
                new_id = db.table(cls.table).insert(attrs)
                results.append({"id": new_id, **attrs})
            else:
                raise DatabaseError(f"{cls.__name__} must set model or table to create rows")
        return results[0] if count == 1 else results
