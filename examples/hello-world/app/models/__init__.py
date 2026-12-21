"""Models for the hello-world example.

A deliberately small, genuine model: an in-memory ``User`` dataclass
with a tiny sample directory.  It is the ``M`` in this example's MVC —
controllers ask it for users instead of hard-coding dicts, and the
``.spans`` views render its attributes.  A real app would back this
with ``spanstack_mvc.Model`` + the ORM (see ``examples/blog``).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class User:
    """One user in the sample directory."""

    id: int
    name: str
    role: str = "member"

    @property
    def greeting(self) -> str:
        return f"Hello, {self.name}!"

    def to_dict(self) -> dict[str, object]:
        return {"id": self.id, "name": self.name, "role": self.role}

    @classmethod
    def all(cls) -> list[User]:
        """Every user in the sample directory, in id order."""
        return list(_DIRECTORY)

    @classmethod
    def find(cls, user_id: int) -> User:
        """The directory user with ``user_id``.

        Ids outside the sample directory still resolve — to a guest
        record carrying just that id — so ``/users/{id}`` keeps its
        original behaviour for any integer id.
        """
        for user in _DIRECTORY:
            if user.id == user_id:
                return user
        return cls(id=user_id, name=f"User {user_id}", role="guest")


_DIRECTORY: tuple[User, ...] = (
    User(id=1, name="Salahuddin", role="admin"),
    User(id=2, name="Zaid", role="member"),
    User(id=42, name="Ada", role="member"),
)

__all__ = ["User"]
