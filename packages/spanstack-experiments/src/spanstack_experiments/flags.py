"""Standalone feature flags with targeting rules and percentage rollout.

Boundary vs spanstack-enterprise: enterprise tenancy flags are static
per-tenant booleans stored on the tenant record (``Tenant.feature_enabled``)
— an admin flips them, every user of that tenant sees the same value. The
flags here are the opposite axis: evaluated per unit (user/account/device)
against context attributes and a deterministic rollout percentage, with no
tenancy, persistence or admin UI. Use enterprise flags for "this tenant has
the billing module", these for "roll the new checkout out to 10% of users
in AF/EU on the pro plan". They compose: check the tenant flag first, then
the rollout flag.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from .bucketing import in_rollout
from .errors import InvalidExperimentError, UnknownExperimentError

Operator = Literal[
    "eq", "ne", "in", "not_in", "gt", "gte", "lt", "lte", "contains", "exists", "regex"
]
_OPERATORS = {"eq", "ne", "in", "not_in", "gt", "gte", "lt", "lte", "contains", "exists", "regex"}


@dataclass(frozen=True)
class TargetingRule:
    """One attribute condition; a flag's rules are ANDed together."""

    attribute: str
    operator: Operator
    value: Any = None

    def __post_init__(self) -> None:
        if not self.attribute:
            raise InvalidExperimentError("rule attribute must be non-empty")
        if self.operator not in _OPERATORS:
            raise InvalidExperimentError(f"unknown operator: {self.operator!r}")
        if self.operator in ("in", "not_in") and not isinstance(self.value, (list, tuple, set)):
            raise InvalidExperimentError(f"{self.operator} needs a list/tuple/set value")
        if self.operator == "regex":
            try:
                re.compile(str(self.value))
            except re.error as exc:
                raise InvalidExperimentError(f"invalid regex: {exc}") from exc

    def matches(self, context: Mapping[str, Any]) -> bool:
        present = self.attribute in context and context[self.attribute] is not None
        if self.operator == "exists":
            return present == bool(self.value if self.value is not None else True)
        if not present:
            return False
        actual = context[self.attribute]
        expected = self.value
        try:
            if self.operator == "eq":
                return bool(actual == expected)
            if self.operator == "ne":
                return bool(actual != expected)
            if self.operator == "in":
                return actual in expected
            if self.operator == "not_in":
                return actual not in expected
            if self.operator == "gt":
                return bool(actual > expected)
            if self.operator == "gte":
                return bool(actual >= expected)
            if self.operator == "lt":
                return bool(actual < expected)
            if self.operator == "lte":
                return bool(actual <= expected)
            if self.operator == "contains":
                return expected in actual
            if self.operator == "regex":
                return re.search(str(expected), str(actual)) is not None
        except TypeError:
            return False  # incomparable types simply don't match
        return False


@dataclass(frozen=True)
class FlagEvaluation:
    key: str
    enabled: bool
    value: Any
    reason: Literal["disabled", "targeting_mismatch", "rollout_excluded", "enabled"]


@dataclass
class FeatureFlag:
    """A boolean flag (or value flag via ``value``/``default_value``).

    Evaluation order: master ``enabled`` switch → targeting rules (all must
    match) → deterministic percentage rollout for the unit. ``unit_id`` is
    taken from the context's ``unit_id``/``user_id``/``id`` attribute unless
    passed explicitly; without one, a partial rollout cannot include the
    caller (reason ``rollout_excluded``) while 100% still enables.
    """

    key: str
    enabled: bool = True
    rollout_percentage: float = 100.0
    rules: tuple[TargetingRule, ...] = ()
    value: Any = True
    default_value: Any = False
    salt: str = ""

    def __post_init__(self) -> None:
        if not self.key or not self.key.strip():
            raise InvalidExperimentError("flag key must be non-empty")
        if not 0.0 <= self.rollout_percentage <= 100.0:
            raise InvalidExperimentError("rollout_percentage must be between 0 and 100")
        self.rules = tuple(self.rules)

    def evaluate(
        self, context: Mapping[str, Any] | None = None, *, unit_id: str | None = None
    ) -> FlagEvaluation:
        ctx: Mapping[str, Any] = context or {}
        if not self.enabled:
            return FlagEvaluation(self.key, False, self.default_value, "disabled")
        if not all(rule.matches(ctx) for rule in self.rules):
            return FlagEvaluation(self.key, False, self.default_value, "targeting_mismatch")
        unit = unit_id or _unit_from_context(ctx)
        if self.rollout_percentage < 100.0 and (
            unit is None
            or not in_rollout(self.key, str(unit), self.rollout_percentage, salt=self.salt)
        ):
            return FlagEvaluation(self.key, False, self.default_value, "rollout_excluded")
        return FlagEvaluation(self.key, True, self.value, "enabled")

    def is_enabled(
        self, context: Mapping[str, Any] | None = None, *, unit_id: str | None = None
    ) -> bool:
        return self.evaluate(context, unit_id=unit_id).enabled


def _unit_from_context(context: Mapping[str, Any]) -> Any:
    for name in ("unit_id", "user_id", "id"):
        if context.get(name) is not None:
            return context[name]
    return None


@dataclass
class FlagSet:
    """A small registry of flags evaluated together (unknown key → default)."""

    flags: dict[str, FeatureFlag] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def __init__(self, flags: Sequence[FeatureFlag] = ()) -> None:
        self.flags = {}
        self._lock = threading.Lock()
        for flag in flags:
            self.add(flag)

    def add(self, flag: FeatureFlag) -> FeatureFlag:
        with self._lock:
            if flag.key in self.flags:
                raise InvalidExperimentError(f"flag already registered: {flag.key}")
            self.flags[flag.key] = flag
        return flag

    def get(self, key: str) -> FeatureFlag:
        try:
            return self.flags[key]
        except KeyError:
            raise UnknownExperimentError(key) from None

    def is_enabled(
        self,
        key: str,
        context: Mapping[str, Any] | None = None,
        *,
        unit_id: str | None = None,
        default: bool = False,
    ) -> bool:
        """Enabled? Unknown keys return ``default`` instead of raising."""
        flag = self.flags.get(key)
        if flag is None:
            return default
        return flag.is_enabled(context, unit_id=unit_id)

    def evaluate_all(
        self, context: Mapping[str, Any] | None = None, *, unit_id: str | None = None
    ) -> dict[str, FlagEvaluation]:
        return {
            key: flag.evaluate(context, unit_id=unit_id) for key, flag in sorted(self.flags.items())
        }
