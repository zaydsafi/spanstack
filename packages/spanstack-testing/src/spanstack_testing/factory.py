# Factory base: definition + sequences + states + make/create.
#
#     class UserFactory(Factory):
#         model = User
#         def definition(self):
#             n = self.next_sequence()
#             return {"name": self.faker.name(), "email": f"user{n}@example.test"}
#         states = {"admin": {"is_admin": True}}
#
#     factory = UserFactory(persist=db.add)   # create() needs a callback
#     user = factory.state("admin").create()
#
# Persistence is deliberately a caller-supplied callback: the factory
# does not guess at an ORM.  create() without one raises RuntimeError
# rather than silently behaving like make().
from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

from spanstack_testing.faker import FakerLite

__all__ = ["Factory"]


class Factory:
    model: Any = dict
    states: dict[str, Any] = {}

    def __init__(
        self,
        faker: FakerLite | None = None,
        *,
        persist: Callable[[Any], Any] | None = None,
        _applied_states: tuple[str, ...] = (),
        _sequences: dict[str, int] | None = None,
    ) -> None:
        self.faker = faker or FakerLite()
        self._persist = persist
        self._applied_states = _applied_states
        self._sequences: dict[str, int] = _sequences if _sequences is not None else {}

    # -- subclass hooks ---------------------------------------------------
    def definition(self) -> dict[str, Any]:
        raise NotImplementedError(f"{type(self).__name__} must define definition()")

    # -- sequences --------------------------------------------------------
    def next_sequence(self, name: str = "default", *, start: int = 1) -> int:
        """Next value of a named sequence (1, 2, 3, ... by default).

        Counters live on the factory instance (shared with state()
        clones), so reuse one instance when sequence continuity matters.
        """
        current = self._sequences.get(name, start - 1) + 1
        self._sequences[name] = current
        return current

    # -- states -----------------------------------------------------------
    def state(self, *names: str) -> Factory:
        """Return a clone with the named states applied (chainable)."""
        for name in names:
            if name not in self.states:
                raise KeyError(
                    f"unknown state {name!r} for {type(self).__name__}; "
                    f"known: {sorted(self.states)}"
                )
        return type(self)(
            self.faker,
            persist=self._persist,
            _applied_states=self._applied_states + names,
            _sequences=self._sequences,
        )

    # Laravel-style alias.
    trait = state

    # -- building ---------------------------------------------------------
    def _attributes(self, overrides: dict[str, Any]) -> dict[str, Any]:
        attributes = dict(self.definition())
        for name in self._applied_states:
            state = self.states[name]
            extra = state(self) if callable(state) else state
            attributes.update(extra)
        attributes.update(overrides)
        # Lazy values: callables from definition()/states are invoked.
        # (Overrides are taken literally so callers can pass callables.)
        for key, value in list(attributes.items()):
            if key not in overrides and callable(value):
                attributes[key] = value()
        return attributes

    def make(self, **overrides: Any) -> Any:
        """Build an instance without persisting it."""
        attributes = self._attributes(overrides)
        if self.model is dict:
            return attributes
        return self.model(**attributes)

    def make_many(self, count: int, **overrides: Any) -> list[Any]:
        if count < 0:
            raise ValueError("count must be >= 0")
        return [self.make(**copy.deepcopy(overrides)) for _ in range(count)]

    def create(self, **overrides: Any) -> Any:
        """Build and persist via the callback given to the constructor.

        The callback receives the instance; its return value (or the
        instance itself when it returns None) is the result.
        """
        if self._persist is None:
            raise RuntimeError(
                f"{type(self).__name__}.create() needs a persistence callback: "
                "pass persist=... to the factory constructor"
            )
        instance = self.make(**overrides)
        result = self._persist(instance)
        return instance if result is None else result

    def create_many(self, count: int, **overrides: Any) -> list[Any]:
        if count < 0:
            raise ValueError("count must be >= 0")
        return [self.create(**copy.deepcopy(overrides)) for _ in range(count)]
