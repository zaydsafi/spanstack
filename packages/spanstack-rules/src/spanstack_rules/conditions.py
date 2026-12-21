"""Condition DSL as plain data (dicts) with safe evaluation.

Grammar::

    {"and": [condition, ...]}        {"or": [condition, ...]}
    {"not": condition}
    {"field": "user.age", "op": "gte", "value": 18}
    {"field": "user.email", "op": "exists"}

Operators: eq, ne, gt, gte, lt, lte, in, not_in, contains, exists,
matches (regex search on a string field). Evaluation walks the data
structure directly — there is no ``eval`` and no code execution, so
conditions can safely come from JSON/config/database rows.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from dataclasses import field as dc_field

from .errors import InvalidConditionError

OPERATORS = (
    "eq",
    "ne",
    "gt",
    "gte",
    "lt",
    "lte",
    "in",
    "not_in",
    "contains",
    "exists",
    "matches",
)

_MISSING = object()


@dataclass(frozen=True)
class ConditionTrace:
    """Outcome of evaluating one condition node (children for and/or/not)."""

    kind: str  # "and" | "or" | "not" | "comparison"
    passed: bool
    field: str | None = None
    op: str | None = None
    expected: object = None
    actual: object = None
    detail: str = ""
    children: tuple[ConditionTrace, ...] = dc_field(default_factory=tuple)

    def describe(self) -> str:
        if self.kind == "comparison":
            base = f"{self.field} {self.op} {self.expected!r} (actual {self.actual!r})"
        else:
            base = self.kind
        status = "pass" if self.passed else "fail"
        return f"[{status}] {base}" + (f" — {self.detail}" if self.detail else "")


def validate_condition(condition, *, _path: str = "condition") -> None:
    """Raise :class:`InvalidConditionError` with a path if malformed."""
    if not isinstance(condition, dict) or not condition:
        raise InvalidConditionError(f"{_path}: condition must be a non-empty dict")
    keys = set(condition)
    if keys & {"and", "or"}:
        if len(keys) != 1:
            raise InvalidConditionError(f"{_path}: 'and'/'or' node must have no other keys")
        key = next(iter(keys))
        children = condition[key]
        if not isinstance(children, (list, tuple)) or not children:
            raise InvalidConditionError(f"{_path}.{key}: must be a non-empty list of conditions")
        for i, child in enumerate(children):
            validate_condition(child, _path=f"{_path}.{key}[{i}]")
        return
    if "not" in keys:
        if keys != {"not"}:
            raise InvalidConditionError(f"{_path}: 'not' node must have no other keys")
        validate_condition(condition["not"], _path=f"{_path}.not")
        return
    # Leaf comparison.
    unknown = keys - {"field", "op", "value"}
    if unknown:
        raise InvalidConditionError(f"{_path}: unknown keys {sorted(unknown)}")
    field_name = condition.get("field")
    if not isinstance(field_name, str) or not field_name.strip():
        raise InvalidConditionError(f"{_path}.field: must be a non-empty string")
    if any(not part for part in field_name.split(".")):
        raise InvalidConditionError(f"{_path}.field: {field_name!r} has an empty path segment")
    op = condition.get("op")
    if op not in OPERATORS:
        raise InvalidConditionError(
            f"{_path}.op: unknown operator {op!r}; expected one of {', '.join(OPERATORS)}"
        )
    if op == "exists":
        return
    if "value" not in condition:
        raise InvalidConditionError(f"{_path}.value: operator {op!r} requires a value")
    value = condition["value"]
    if op in ("in", "not_in") and not isinstance(value, (list, tuple, set, frozenset)):
        raise InvalidConditionError(f"{_path}.value: operator {op!r} requires a list of values")
    if op == "matches":
        if not isinstance(value, str):
            raise InvalidConditionError(f"{_path}.value: 'matches' requires a regex string")
        try:
            re.compile(value)
        except re.error as exc:
            raise InvalidConditionError(f"{_path}.value: invalid regex: {exc}") from None


def _resolve(context, field_name: str):
    """Dotted lookup into nested dicts (numeric segments index sequences)."""
    current = context
    for part in field_name.split("."):
        if isinstance(current, dict):
            if part not in current:
                return _MISSING
            current = current[part]
        elif isinstance(current, (list, tuple)) and part.isdigit():
            index = int(part)
            if index >= len(current):
                return _MISSING
            current = current[index]
        else:
            return _MISSING
    return current


def _compare(op: str, actual, expected) -> tuple[bool, str]:
    try:
        if op == "eq":
            return actual == expected, ""
        if op == "ne":
            return actual != expected, ""
        if op == "gt":
            return actual > expected, ""
        if op == "gte":
            return actual >= expected, ""
        if op == "lt":
            return actual < expected, ""
        if op == "lte":
            return actual <= expected, ""
        if op == "in":
            return actual in expected, ""
        if op == "not_in":
            return actual not in expected, ""
        if op == "contains":
            if isinstance(actual, str):
                if not isinstance(expected, str):
                    return False, "contains on a string field needs a string value"
                return expected in actual, ""
            if isinstance(actual, (list, tuple, set, frozenset, dict)):
                return expected in actual, ""
            return False, f"contains is not supported for {type(actual).__name__}"
        if op == "matches":
            if not isinstance(actual, str):
                return False, "matches needs a string field"
            return re.search(expected, actual) is not None, ""
    except TypeError:
        return False, f"cannot compare {type(actual).__name__} with {type(expected).__name__}"
    return False, f"unknown operator {op!r}"  # unreachable after validation


def evaluate_condition(condition, context: dict) -> ConditionTrace:
    """Evaluate a condition dict against ``context``; returns a trace.

    A missing field makes every comparison fail (including ``ne`` /
    ``not_in``) except ``exists``, which reports presence. Type
    mismatches fail with an explanatory ``detail`` instead of raising.
    """
    validate_condition(condition)
    if not isinstance(context, dict):
        raise InvalidConditionError("context must be a dict")
    return _evaluate(condition, context)


def _evaluate(condition: dict, context: dict) -> ConditionTrace:
    if "and" in condition:
        children = tuple(_evaluate(c, context) for c in condition["and"])
        return ConditionTrace("and", all(c.passed for c in children), children=children)
    if "or" in condition:
        children = tuple(_evaluate(c, context) for c in condition["or"])
        return ConditionTrace("or", any(c.passed for c in children), children=children)
    if "not" in condition:
        child = _evaluate(condition["not"], context)
        return ConditionTrace("not", not child.passed, children=(child,))
    field_name, op = condition["field"], condition["op"]
    expected = condition.get("value")
    actual = _resolve(context, field_name)
    if op == "exists":
        present = actual is not _MISSING
        return ConditionTrace(
            "comparison",
            present,
            field=field_name,
            op=op,
            expected=None,
            actual=None if not present else actual,
            detail="" if present else "field is missing",
        )
    if actual is _MISSING:
        return ConditionTrace(
            "comparison",
            False,
            field=field_name,
            op=op,
            expected=expected,
            actual=None,
            detail="field is missing",
        )
    passed, detail = _compare(op, actual, expected)
    return ConditionTrace(
        "comparison",
        passed,
        field=field_name,
        op=op,
        expected=expected,
        actual=actual,
        detail=detail,
    )
