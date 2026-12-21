# FakerLite: a small seeded fake-data generator (stdlib only).
#
# Not a Faker replacement — just the handful of generators tests reach
# for, with deterministic output for a given seed so failures reproduce.
from __future__ import annotations

import random
import re
import uuid
from datetime import date, datetime, timedelta

__all__ = ["FakerLite"]

_FIRST_NAMES = (
    "Aisha",
    "Amara",
    "Ben",
    "Carmen",
    "David",
    "Elena",
    "Farid",
    "Grace",
    "Hassan",
    "Ines",
    "Jonas",
    "Kira",
    "Liam",
    "Maya",
    "Noah",
    "Omar",
    "Priya",
    "Ruth",
    "Salahuddin",
    "Tara",
    "Umar",
    "Vera",
    "Wren",
    "Yusuf",
    "Zainab",
    "Zoe",
)
_LAST_NAMES = (
    "Ahmadi",
    "Brown",
    "Chen",
    "Diallo",
    "Evans",
    "Fischer",
    "Garcia",
    "Haddad",
    "Iversen",
    "Johnson",
    "Khan",
    "Lopez",
    "Mensah",
    "Novak",
    "Osei",
    "Patel",
    "Rossi",
    "Safi",
    "Tanaka",
    "Uddin",
    "Vargas",
    "Weber",
    "Xu",
    "Yilmaz",
    "Zhang",
)
_WORDS = (
    "amber",
    "bridge",
    "cinder",
    "delta",
    "ember",
    "falcon",
    "granite",
    "harbor",
    "ivory",
    "juniper",
    "kepler",
    "lantern",
    "meadow",
    "nectar",
    "onyx",
    "prairie",
    "quartz",
    "river",
    "saffron",
    "timber",
    "umbra",
    "velvet",
    "willow",
    "yonder",
    "zephyr",
    "atlas",
    "birch",
    "cobalt",
    "dune",
    "elm",
    "fjord",
    "glacier",
)


class FakerLite:
    """Seeded fake data: names, emails, words, uuids, ints, dates."""

    def __init__(self, seed: int | str | None = None) -> None:
        self._random = random.Random(seed)

    def seed(self, seed: int | str | None) -> None:
        """Reseed, restarting the deterministic sequence."""
        self._random.seed(seed)

    # -- people ---------------------------------------------------------
    def first_name(self) -> str:
        return self._random.choice(_FIRST_NAMES)

    def last_name(self) -> str:
        return self._random.choice(_LAST_NAMES)

    def name(self) -> str:
        return f"{self.first_name()} {self.last_name()}"

    def user_name(self) -> str:
        base = f"{self.first_name()}.{self.last_name()}".lower()
        return re.sub(r"[^a-z0-9.]", "", base)

    def email(self, domain: str = "example.test") -> str:
        return f"{self.user_name()}{self._random.randint(1, 999)}@{domain}"

    # -- text -----------------------------------------------------------
    def word(self) -> str:
        return self._random.choice(_WORDS)

    def words(self, count: int = 3) -> list[str]:
        if count < 0:
            raise ValueError("count must be >= 0")
        return [self.word() for _ in range(count)]

    def sentence(self, words: int = 6) -> str:
        if words <= 0:
            raise ValueError("words must be positive")
        text = " ".join(self.words(words))
        return text[0].upper() + text[1:] + "."

    def paragraph(self, sentences: int = 3) -> str:
        if sentences <= 0:
            raise ValueError("sentences must be positive")
        return " ".join(self.sentence() for _ in range(sentences))

    def slug(self, words: int = 3) -> str:
        return "-".join(self.words(words))

    # -- values ---------------------------------------------------------
    def uuid4(self) -> uuid.UUID:
        """Deterministic UUID (version/variant bits set like a real v4)."""
        return uuid.UUID(int=self._random.getrandbits(128), version=4)

    def integer(self, minimum: int = 0, maximum: int = 100) -> int:
        if maximum < minimum:
            raise ValueError("maximum must be >= minimum")
        return self._random.randint(minimum, maximum)

    # Familiar alias.
    random_int = integer

    def boolean(self, chance: float = 0.5) -> bool:
        if not 0.0 <= chance <= 1.0:
            raise ValueError("chance must be between 0 and 1")
        return self._random.random() < chance

    def choice(self, options):  # type: ignore[no-untyped-def]
        options = list(options)
        if not options:
            raise ValueError("options must not be empty")
        return self._random.choice(options)

    # -- dates ----------------------------------------------------------
    def date_between(self, start: date, end: date) -> date:
        if end < start:
            raise ValueError("end must be >= start")
        return start + timedelta(days=self._random.randint(0, (end - start).days))

    def date(self, *, days_ago: int = 365) -> date:
        """A date within the last ``days_ago`` days (inclusive)."""
        if days_ago < 0:
            raise ValueError("days_ago must be >= 0")
        today = date.today()
        return self.date_between(today - timedelta(days=days_ago), today)

    def datetime(self, *, days_ago: int = 365) -> datetime:
        day = self.date(days_ago=days_ago)
        return datetime(
            day.year,
            day.month,
            day.day,
            self.integer(0, 23),
            self.integer(0, 59),
            self.integer(0, 59),
        )
