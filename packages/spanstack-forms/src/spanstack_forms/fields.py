"""Declarative form field schema."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from spanstack_forms.validators import Validator

FIELD_TYPES = (
    "text",
    "email",
    "password",
    "number",
    "date",
    "select",
    "radio",
    "checkbox",
    "textarea",
    "file",
    "hidden",
)

_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")

# A visibility/requirement condition:
#   callable(data) -> bool
#   ("field", expected)                equality
#   ("field", op, expected)            op in eq/ne/in/not_in/truthy/falsy
#   {"field": name, "equals": value}   (also "in": [...], "truthy": True)
Condition = Any


@dataclass(frozen=True)
class Choice:
    value: str
    label: str

    @classmethod
    def coerce(cls, raw: Any) -> Choice:
        if isinstance(raw, Choice):
            return raw
        if isinstance(raw, Mapping):
            value = str(raw["value"])
            return cls(value, str(raw.get("label", value)))
        if isinstance(raw, (tuple, list)) and len(raw) == 2:
            return cls(str(raw[0]), str(raw[1]))
        return cls(str(raw), str(raw))


@dataclass(frozen=True)
class FileValue:
    """Cleaned value of a file field (content kept only if supplied)."""

    filename: str
    content_type: str = ""
    size: int = 0
    content: bytes = b""

    def to_dict(self) -> dict[str, Any]:
        """Metadata only — file bytes are never exported/stored by default."""
        return {
            "filename": self.filename,
            "content_type": self.content_type,
            "size": self.size,
        }


def _values_equal(actual: Any, expected: Any) -> bool:
    if isinstance(expected, bool) or isinstance(actual, bool):
        truthy = {"1", "true", "on", "yes"}
        actual_bool = actual if isinstance(actual, bool) else str(actual).lower() in truthy
        expected_bool = expected if isinstance(expected, bool) else str(expected).lower() in truthy
        return actual_bool == expected_bool
    if actual is None:
        return expected is None or expected == ""
    return str(actual) == str(expected)


def evaluate_condition(condition: Condition, data: Mapping[str, Any]) -> bool:
    """Evaluate a ``visible_if`` / ``required_if`` condition against data."""
    if condition is None:
        return True
    if callable(condition):
        return bool(condition(data))
    if isinstance(condition, Mapping):
        name = str(condition["field"])
        actual = data.get(name)
        if "equals" in condition:
            return _values_equal(actual, condition["equals"])
        if "not_equals" in condition:
            return not _values_equal(actual, condition["not_equals"])
        if "in" in condition:
            return any(_values_equal(actual, item) for item in condition["in"])
        if condition.get("truthy"):
            return bool(actual) and str(actual).lower() not in {"0", "false", "off", "no"}
        return bool(actual)
    if isinstance(condition, (tuple, list)):
        if len(condition) == 2:
            name, expected = condition
            return _values_equal(data.get(str(name)), expected)
        if len(condition) == 3:
            name, op, expected = condition
            actual = data.get(str(name))
            if op == "eq":
                return _values_equal(actual, expected)
            if op == "ne":
                return not _values_equal(actual, expected)
            if op == "in":
                return any(_values_equal(actual, item) for item in expected)
            if op == "not_in":
                return not any(_values_equal(actual, item) for item in expected)
            if op == "truthy":
                return bool(actual) and str(actual).lower() not in {"0", "false", "off", "no"}
            if op == "falsy":
                return not actual or str(actual).lower() in {"0", "false", "off", "no"}
            raise ValueError(f"unknown condition operator: {op!r}")
    raise ValueError(f"unsupported condition: {condition!r}")


@dataclass(frozen=True)
class FormField:
    """One declarative field.

    ``visible_if``: when the condition is false the field is not rendered,
    not required and excluded from cleaned data. ``required_if`` makes the
    field required only when its condition holds (a visible field with
    ``required=True`` is always required).
    """

    name: str
    type: str = "text"
    label: str | None = None
    required: bool = False
    choices: Sequence[Any] = ()
    validators: Sequence[Validator] = ()
    help_text: str | None = None
    placeholder: str | None = None
    default: Any = None
    visible_if: Condition = None
    required_if: Condition = None
    rows: int = 4
    accept: str | None = None
    autocomplete: str | None = None
    attrs: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not _NAME_RE.match(self.name):
            raise ValueError(f"invalid field name: {self.name!r}")
        if self.type not in FIELD_TYPES:
            raise ValueError(f"field type must be one of {FIELD_TYPES}, got {self.type!r}")
        object.__setattr__(self, "choices", tuple(Choice.coerce(c) for c in self.choices))
        object.__setattr__(self, "validators", tuple(self.validators))
        object.__setattr__(self, "attrs", dict(self.attrs))
        if self.type in ("select", "radio") and not self.choices:
            raise ValueError(f"{self.type} field {self.name!r} requires choices")

    @property
    def display_label(self) -> str:
        return self.label or self.name.replace("_", " ").replace("-", " ").title()

    @property
    def choice_values(self) -> tuple[str, ...]:
        return tuple(choice.value for choice in self.choices)  # type: ignore[attr-defined]

    def is_visible(self, data: Mapping[str, Any]) -> bool:
        return evaluate_condition(self.visible_if, data)

    def is_required(self, data: Mapping[str, Any]) -> bool:
        if not self.is_visible(data):
            return False
        if self.required:
            return True
        if self.required_if is not None:
            return evaluate_condition(self.required_if, data)
        return False


# Convenience constructors keep schemas terse.
def _make(type_: str) -> Callable[..., FormField]:
    def factory(name: str, **kwargs: Any) -> FormField:
        return FormField(name, type=type_, **kwargs)

    factory.__name__ = f"{type_}_field"
    return factory


text_field = _make("text")
email_field = _make("email")
password_field = _make("password")
number_field = _make("number")
date_field = _make("date")
select_field = _make("select")
radio_field = _make("radio")
checkbox_field = _make("checkbox")
textarea_field = _make("textarea")
file_field = _make("file")
hidden_field = _make("hidden")
