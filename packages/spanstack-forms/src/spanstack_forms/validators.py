"""Small composable validators for form fields.

A validator is any callable ``value -> None | bool | str``: return ``None``
or ``True`` for valid, ``False`` for a generic failure, a string for a
specific error message, or raise ``ValueError(message)``.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

Validator = Callable[[Any], "bool | str | None"]


def min_length(length: int, message: str | None = None) -> Validator:
    def check(value: Any) -> str | None:
        if value is not None and len(str(value)) < length:
            return message or f"Must be at least {length} characters."
        return None

    return check


def max_length(length: int, message: str | None = None) -> Validator:
    def check(value: Any) -> str | None:
        if value is not None and len(str(value)) > length:
            return message or f"Must be at most {length} characters."
        return None

    return check


def pattern(regex: str, message: str | None = None) -> Validator:
    compiled = re.compile(regex)

    def check(value: Any) -> str | None:
        if value is not None and not compiled.search(str(value)):
            return message or "Invalid format."
        return None

    return check


def min_value(minimum: float, message: str | None = None) -> Validator:
    def check(value: Any) -> str | None:
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value < minimum:
            return message or f"Must be at least {minimum:g}."
        return None

    return check


def max_value(maximum: float, message: str | None = None) -> Validator:
    def check(value: Any) -> str | None:
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > maximum:
            return message or f"Must be at most {maximum:g}."
        return None

    return check


def one_of(values: Any, message: str | None = None) -> Validator:
    allowed = list(values)

    def check(value: Any) -> str | None:
        if value is not None and value not in allowed:
            return message or "Select a valid choice."
        return None

    return check


def run_validators(validators: Any, value: Any) -> list[str]:
    """Run validators, collecting error messages (never raises)."""
    errors: list[str] = []
    for validator in validators or ():
        try:
            result = validator(value)
        except ValueError as exc:
            errors.append(str(exc) or "Invalid value.")
            continue
        if result is None or result is True:
            continue
        errors.append(result if isinstance(result, str) else "Invalid value.")
    return errors
