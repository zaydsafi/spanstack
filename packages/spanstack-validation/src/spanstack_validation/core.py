"""Schema and field validation for Spanstack.

Design notes
------------
* ``Schema.validate(data)`` returns a *cleaned* dict (coerced types,
  stripped strings, defaults applied) or raises :class:`ValidationError`
  whose ``errors`` map dotted/indexed paths (``address.city``,
  ``tags[1]``) to lists of localized messages.
* Unknown keys are ignored by default; pass ``unknown="raise"`` to reject
  them or ``unknown="keep"`` to copy them into the cleaned output.
* A required :class:`String` that is empty after stripping counts as
  missing.  Missing optional fields are omitted unless they declare a
  ``default`` (value or zero-arg callable, applied as-is).
* ``required_if`` (a ``(field_name, expected)`` tuple or a
  ``callable(data) -> bool``) overrides ``required``: the field is
  required exactly when the condition holds for the sibling data.
* Custom ``validators`` are callables taking ``(value)`` or
  ``(value, data)`` and returning ``True``/``None`` (ok), ``False``
  (generic "custom" message) or a string (used as the error message).
  Async validators work with :meth:`Schema.validate_async`; calling the
  sync API with one raises ``TypeError`` telling you to switch.
"""

from __future__ import annotations

import inspect
import math
import re
from collections.abc import Callable, Mapping
from datetime import date, datetime
from typing import Any as _Any
from urllib.parse import parse_qsl, urlparse

from spanstack_validation.messages import format_message, normalize_locale

__all__ = [
    "Any",
    "Boolean",
    "Date",
    "Email",
    "Field",
    "Integer",
    "List",
    "Nested",
    "Number",
    "Schema",
    "String",
    "Url",
    "ValidationError",
    "validate",
    "validate_async",
    "validate_request",
]


class _Missing:
    _instance: _Missing | None = None

    def __new__(cls) -> _Missing:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __bool__(self) -> bool:
        return False

    def __repr__(self) -> str:
        return "MISSING"


MISSING = _Missing()

Errors = dict[str, list[str]]


class ValidationError(Exception):
    """Raised when data fails validation.

    ``errors`` maps field paths to message lists; ``messages`` is the
    flat list of every message.
    """

    def __init__(self, errors: Errors) -> None:
        self.errors: Errors = {path: list(msgs) for path, msgs in errors.items()}
        super().__init__(self._render())

    @property
    def messages(self) -> list[str]:
        return [msg for msgs in self.errors.values() for msg in msgs]

    def _render(self) -> str:
        parts = [f"{path}: {'; '.join(msgs)}" for path, msgs in self.errors.items()]
        return "Validation failed: " + " | ".join(parts)


def _add(errors: Errors, path: str, message: str) -> None:
    errors.setdefault(path, []).append(message)


def _validator_arity(fn: Callable[..., _Any]) -> int:
    try:
        params = inspect.signature(fn).parameters.values()
    except (TypeError, ValueError):
        return 1
    count = 0
    for param in params:
        if param.kind is inspect.Parameter.VAR_POSITIONAL:
            return 2
        if param.kind in (param.POSITIONAL_ONLY, param.POSITIONAL_OR_KEYWORD):
            count += 1
    return count


class Field:
    """Base class for all fields. See module docstring for semantics."""

    type_name = "value"
    json_type: str | None = None
    json_format: str | None = None

    def __init__(
        self,
        *,
        required: bool = True,
        default: _Any = MISSING,
        allow_none: bool = False,
        validators: list[Callable[..., _Any]] | None = None,
        required_if: tuple[str, _Any] | Callable[[Mapping[str, _Any]], bool] | None = None,
        choices: list[_Any] | tuple[_Any, ...] | None = None,
    ) -> None:
        self.required = required
        self.default = default
        self.allow_none = allow_none
        self.validators = list(validators or [])
        self.required_if = required_if
        self.choices = list(choices) if choices is not None else None

    # -- requirement -----------------------------------------------------
    def is_required(self, data: Mapping[str, _Any]) -> bool:
        if self.required_if is None:
            return self.required
        if callable(self.required_if):
            return bool(self.required_if(data))
        field_name, expected = self.required_if
        return data.get(field_name) == expected

    # -- conversion hooks (overridden by concrete fields) ----------------
    def _convert(self, value: _Any, path: str, locale: str, errors: Errors) -> tuple[bool, _Any]:
        return True, value

    def _after_convert_sync(
        self, value: _Any, path: str, data: Mapping[str, _Any], locale: str, errors: Errors
    ) -> tuple[bool, _Any]:
        return True, value

    async def _after_convert_async(
        self, value: _Any, path: str, data: Mapping[str, _Any], locale: str, errors: Errors
    ) -> tuple[bool, _Any]:
        return self._after_convert_sync(value, path, data, locale, errors)

    def _fail(
        self, errors: Errors, path: str, locale: str, key: str, **params: _Any
    ) -> tuple[bool, _Any]:
        _add(errors, path, format_message(locale, key, path, **params))
        return False, None

    # -- custom validators ------------------------------------------------
    def _interpret(self, result: _Any, path: str, locale: str, errors: Errors) -> bool:
        if result is None or result is True:
            return True
        if isinstance(result, str):
            _add(errors, path, result)
            return False
        if not result:
            _add(errors, path, format_message(locale, "custom", path))
            return False
        return True

    def _call_validator(
        self, fn: Callable[..., _Any], value: _Any, data: Mapping[str, _Any]
    ) -> _Any:
        if _validator_arity(fn) >= 2:
            return fn(value, data)
        return fn(value)

    def _run_validators_sync(
        self, value: _Any, path: str, data: Mapping[str, _Any], locale: str, errors: Errors
    ) -> bool:
        ok = True
        for fn in self.validators:
            result = self._call_validator(fn, value, data)
            if inspect.iscoroutine(result):
                result.close()
                raise TypeError(f"validator for {path!r} is async; use validate_async() instead")
            ok = self._interpret(result, path, locale, errors) and ok
        return ok

    async def _run_validators_async(
        self, value: _Any, path: str, data: Mapping[str, _Any], locale: str, errors: Errors
    ) -> bool:
        ok = True
        for fn in self.validators:
            result = self._call_validator(fn, value, data)
            if inspect.isawaitable(result):
                result = await result
            ok = self._interpret(result, path, locale, errors) and ok
        return ok

    # -- main entry points -------------------------------------------------
    def _precheck(
        self, value: _Any, path: str, data: Mapping[str, _Any], locale: str, errors: Errors
    ) -> tuple[bool, _Any] | None:
        """Handle ``None``; return a finished result or ``None`` to continue."""
        if value is not None:
            return None
        if self.allow_none:
            return True, None
        if self.is_required(data):
            return self._fail(errors, path, locale, "required")
        return self._fail(errors, path, locale, "type", expected=self.type_name)

    def _check_choices(self, value: _Any, path: str, locale: str, errors: Errors) -> bool:
        if self.choices is None or value in self.choices:
            return True
        rendered = ", ".join(str(choice) for choice in self.choices)
        _add(errors, path, format_message(locale, "choices", path, choices=rendered))
        return False

    def clean_sync(
        self, value: _Any, path: str, data: Mapping[str, _Any], locale: str, errors: Errors
    ) -> tuple[bool, _Any]:
        pre = self._precheck(value, path, data, locale, errors)
        if pre is not None:
            return pre
        ok, cleaned = self._convert(value, path, locale, errors)
        if not ok:
            return False, None
        ok, cleaned = self._after_convert_sync(cleaned, path, data, locale, errors)
        if not ok:
            return False, None
        if not self._check_choices(cleaned, path, locale, errors):
            return False, None
        if not self._run_validators_sync(cleaned, path, data, locale, errors):
            return False, None
        return True, cleaned

    async def clean_async(
        self, value: _Any, path: str, data: Mapping[str, _Any], locale: str, errors: Errors
    ) -> tuple[bool, _Any]:
        pre = self._precheck(value, path, data, locale, errors)
        if pre is not None:
            return pre
        ok, cleaned = self._convert(value, path, locale, errors)
        if not ok:
            return False, None
        ok, cleaned = await self._after_convert_async(cleaned, path, data, locale, errors)
        if not ok:
            return False, None
        if not self._check_choices(cleaned, path, locale, errors):
            return False, None
        if not await self._run_validators_async(cleaned, path, data, locale, errors):
            return False, None
        return True, cleaned

    # -- JSON Schema --------------------------------------------------------
    def to_json_schema(self) -> dict[str, _Any]:
        schema: dict[str, _Any] = {}
        if self.json_type is not None:
            schema["type"] = [self.json_type, "null"] if self.allow_none else self.json_type
        if self.json_format is not None:
            schema["format"] = self.json_format
        if self.choices is not None:
            schema["enum"] = list(self.choices)
        if (
            self.default is not MISSING
            and not callable(self.default)
            and isinstance(self.default, (str, int, float, bool, type(None)))
        ):
            schema["default"] = self.default
        return schema


class Any(Field):  # noqa: A001 - public API name required by the brief
    """Accepts any value unchanged."""

    type_name = "any"


class String(Field):
    """A string; stripped by default. ``pattern`` must *fully* match."""

    type_name = "string"
    json_type = "string"

    def __init__(
        self,
        *,
        min_length: int | None = None,
        max_length: int | None = None,
        pattern: str | re.Pattern[str] | None = None,
        strip: bool = True,
        **kwargs: _Any,
    ) -> None:
        super().__init__(**kwargs)
        self.min_length = min_length
        self.max_length = max_length
        self.pattern = re.compile(pattern) if isinstance(pattern, str) else pattern
        self.strip = strip

    def _convert(self, value: _Any, path: str, locale: str, errors: Errors) -> tuple[bool, _Any]:
        if not isinstance(value, str):
            return self._fail(errors, path, locale, "type", expected=self.type_name)
        cleaned = value.strip() if self.strip else value
        return self._check_string(cleaned, path, locale, errors)

    def _check_string(
        self, cleaned: str, path: str, locale: str, errors: Errors
    ) -> tuple[bool, _Any]:
        if self.min_length is not None and len(cleaned) < self.min_length:
            return self._fail(errors, path, locale, "min_length", min=self.min_length)
        if self.max_length is not None and len(cleaned) > self.max_length:
            return self._fail(errors, path, locale, "max_length", max=self.max_length)
        if self.pattern is not None and self.pattern.fullmatch(cleaned) is None:
            return self._fail(errors, path, locale, "pattern")
        return True, cleaned

    def to_json_schema(self) -> dict[str, _Any]:
        schema = super().to_json_schema()
        if self.min_length is not None:
            schema["minLength"] = self.min_length
        if self.max_length is not None:
            schema["maxLength"] = self.max_length
        if self.pattern is not None:
            schema["pattern"] = self.pattern.pattern
        return schema


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class Email(String):
    type_name = "email"
    json_format = "email"

    def _check_string(
        self, cleaned: str, path: str, locale: str, errors: Errors
    ) -> tuple[bool, _Any]:
        ok, value = super()._check_string(cleaned, path, locale, errors)
        if not ok:
            return ok, value
        if _EMAIL_RE.match(cleaned) is None or len(cleaned) > 254:
            return self._fail(errors, path, locale, "email")
        return True, cleaned


class Url(String):
    type_name = "url"
    json_format = "uri"

    def _check_string(
        self, cleaned: str, path: str, locale: str, errors: Errors
    ) -> tuple[bool, _Any]:
        ok, value = super()._check_string(cleaned, path, locale, errors)
        if not ok:
            return ok, value
        parsed = urlparse(cleaned)
        if parsed.scheme not in ("http", "https") or not parsed.netloc or " " in cleaned:
            return self._fail(errors, path, locale, "url")
        return True, cleaned


class _Numeric(Field):
    def __init__(
        self,
        *,
        min_value: float | None = None,
        max_value: float | None = None,
        **kwargs: _Any,
    ) -> None:
        super().__init__(**kwargs)
        self.min_value = min_value
        self.max_value = max_value

    def _check_range(
        self, cleaned: float, path: str, locale: str, errors: Errors
    ) -> tuple[bool, _Any]:
        if self.min_value is not None and cleaned < self.min_value:
            return self._fail(errors, path, locale, "min_value", min=self.min_value)
        if self.max_value is not None and cleaned > self.max_value:
            return self._fail(errors, path, locale, "max_value", max=self.max_value)
        return True, cleaned

    def to_json_schema(self) -> dict[str, _Any]:
        schema = super().to_json_schema()
        if self.min_value is not None:
            schema["minimum"] = self.min_value
        if self.max_value is not None:
            schema["maximum"] = self.max_value
        return schema


class Integer(_Numeric):
    """An integer; numeric strings coerce (``"42"`` -> ``42``), bools don't."""

    type_name = "integer"
    json_type = "integer"

    def _convert(self, value: _Any, path: str, locale: str, errors: Errors) -> tuple[bool, _Any]:
        cleaned: int | None = None
        if isinstance(value, bool):
            cleaned = None
        elif isinstance(value, int):
            cleaned = value
        elif isinstance(value, float) and value.is_integer():
            cleaned = int(value)
        elif isinstance(value, str):
            try:
                cleaned = int(value.strip(), 10)
            except ValueError:
                cleaned = None
        if cleaned is None:
            return self._fail(errors, path, locale, "type", expected=self.type_name)
        return self._check_range(cleaned, path, locale, errors)


class Number(_Numeric):
    """A float; numeric strings coerce, bools and NaN/infinity don't."""

    type_name = "number"
    json_type = "number"

    def _convert(self, value: _Any, path: str, locale: str, errors: Errors) -> tuple[bool, _Any]:
        cleaned: float | None = None
        if isinstance(value, bool):
            cleaned = None
        elif isinstance(value, (int, float)):
            cleaned = float(value)
        elif isinstance(value, str):
            try:
                cleaned = float(value.strip())
            except ValueError:
                cleaned = None
        if cleaned is None or not math.isfinite(cleaned):
            return self._fail(errors, path, locale, "type", expected=self.type_name)
        return self._check_range(cleaned, path, locale, errors)


_TRUE_WORDS = {"true", "1", "yes", "on"}
_FALSE_WORDS = {"false", "0", "no", "off"}


class Boolean(Field):
    """A boolean; ``"true/false/1/0/yes/no/on/off"`` and ``0``/``1`` coerce."""

    type_name = "boolean"
    json_type = "boolean"

    def _convert(self, value: _Any, path: str, locale: str, errors: Errors) -> tuple[bool, _Any]:
        if isinstance(value, bool):
            return True, value
        if isinstance(value, int) and value in (0, 1):
            return True, bool(value)
        if isinstance(value, str):
            word = value.strip().lower()
            if word in _TRUE_WORDS:
                return True, True
            if word in _FALSE_WORDS:
                return True, False
        return self._fail(errors, path, locale, "boolean")


class Date(Field):
    """A ``datetime.date``; accepts date/datetime objects or ISO strings."""

    type_name = "date"
    json_type = "string"
    json_format = "date"

    def _convert(self, value: _Any, path: str, locale: str, errors: Errors) -> tuple[bool, _Any]:
        if isinstance(value, datetime):
            return True, value.date()
        if isinstance(value, date):
            return True, value
        if isinstance(value, str):
            text = value.strip()
            try:
                return True, date.fromisoformat(text)
            except ValueError:
                pass
            try:
                return True, datetime.fromisoformat(text).date()
            except ValueError:
                pass
        return self._fail(errors, path, locale, "date")


class List(Field):
    """A list whose items are validated by ``item`` (default: any)."""

    type_name = "list"
    json_type = "array"

    def __init__(
        self,
        item: Field | None = None,
        *,
        min_items: int | None = None,
        max_items: int | None = None,
        **kwargs: _Any,
    ) -> None:
        super().__init__(**kwargs)
        self.item = item if item is not None else Any()
        self.min_items = min_items
        self.max_items = max_items

    def _convert(self, value: _Any, path: str, locale: str, errors: Errors) -> tuple[bool, _Any]:
        if not isinstance(value, (list, tuple)):
            return self._fail(errors, path, locale, "list")
        items = list(value)
        if self.min_items is not None and len(items) < self.min_items:
            return self._fail(errors, path, locale, "min_items", min=self.min_items)
        if self.max_items is not None and len(items) > self.max_items:
            return self._fail(errors, path, locale, "max_items", max=self.max_items)
        return True, items

    def _after_convert_sync(
        self, value: _Any, path: str, data: Mapping[str, _Any], locale: str, errors: Errors
    ) -> tuple[bool, _Any]:
        cleaned: list[_Any] = []
        ok = True
        for index, item_value in enumerate(value):
            item_ok, item_cleaned = self.item.clean_sync(
                item_value, f"{path}[{index}]", data, locale, errors
            )
            ok = item_ok and ok
            cleaned.append(item_cleaned)
        return ok, cleaned

    async def _after_convert_async(
        self, value: _Any, path: str, data: Mapping[str, _Any], locale: str, errors: Errors
    ) -> tuple[bool, _Any]:
        cleaned: list[_Any] = []
        ok = True
        for index, item_value in enumerate(value):
            item_ok, item_cleaned = await self.item.clean_async(
                item_value, f"{path}[{index}]", data, locale, errors
            )
            ok = item_ok and ok
            cleaned.append(item_cleaned)
        return ok, cleaned

    def to_json_schema(self) -> dict[str, _Any]:
        schema = super().to_json_schema()
        schema["items"] = self.item.to_json_schema()
        if self.min_items is not None:
            schema["minItems"] = self.min_items
        if self.max_items is not None:
            schema["maxItems"] = self.max_items
        return schema


class Schema:
    """A mapping of field names to :class:`Field` instances."""

    def __init__(
        self,
        fields: Mapping[str, Field],
        *,
        locale: str = "en",
        unknown: str = "ignore",
    ) -> None:
        if unknown not in ("ignore", "raise", "keep"):
            raise ValueError("unknown must be 'ignore', 'raise' or 'keep'")
        self.fields: dict[str, Field] = dict(fields)
        self.locale = normalize_locale(locale)
        self.unknown = unknown

    # -- internals ---------------------------------------------------------
    def _handle_unknown(
        self,
        data: Mapping[str, _Any],
        cleaned: dict[str, _Any],
        prefix: str,
        locale: str,
        errors: Errors,
    ) -> None:
        for key in data:
            if key in self.fields:
                continue
            path = f"{prefix}{key}"
            if self.unknown == "raise":
                _add(errors, path, format_message(locale, "unknown", path))
            elif self.unknown == "keep":
                cleaned[key] = data[key]

    def _missing(
        self,
        name: str,
        field: Field,
        data: Mapping[str, _Any],
        cleaned: dict[str, _Any],
        prefix: str,
        locale: str,
        errors: Errors,
    ) -> None:
        if field.is_required(data):
            path = f"{prefix}{name}"
            _add(errors, path, format_message(locale, "required", path))
        elif field.default is not MISSING:
            cleaned[name] = field.default() if callable(field.default) else field.default

    def _validate_dict_sync(
        self, data: Mapping[str, _Any], locale: str, prefix: str = ""
    ) -> tuple[dict[str, _Any], Errors]:
        cleaned: dict[str, _Any] = {}
        errors: Errors = {}
        for name, field in self.fields.items():
            path = f"{prefix}{name}"
            if name not in data:
                self._missing(name, field, data, cleaned, prefix, locale, errors)
                continue
            value = data[name]
            if (
                isinstance(field, String)
                and isinstance(value, str)
                and field.is_required(data)
                and not value.strip()
            ):
                _add(errors, path, format_message(locale, "required", path))
                continue
            ok, result = field.clean_sync(value, path, data, locale, errors)
            if ok:
                cleaned[name] = result
        self._handle_unknown(data, cleaned, prefix, locale, errors)
        return cleaned, errors

    async def _validate_dict_async(
        self, data: Mapping[str, _Any], locale: str, prefix: str = ""
    ) -> tuple[dict[str, _Any], Errors]:
        cleaned: dict[str, _Any] = {}
        errors: Errors = {}
        for name, field in self.fields.items():
            path = f"{prefix}{name}"
            if name not in data:
                self._missing(name, field, data, cleaned, prefix, locale, errors)
                continue
            value = data[name]
            if (
                isinstance(field, String)
                and isinstance(value, str)
                and field.is_required(data)
                and not value.strip()
            ):
                _add(errors, path, format_message(locale, "required", path))
                continue
            ok, result = await field.clean_async(value, path, data, locale, errors)
            if ok:
                cleaned[name] = result
        self._handle_unknown(data, cleaned, prefix, locale, errors)
        return cleaned, errors

    # -- public API ----------------------------------------------------------
    def validate(self, data: Mapping[str, _Any], *, locale: str | None = None) -> dict[str, _Any]:
        """Return cleaned data or raise :class:`ValidationError`."""
        loc = normalize_locale(locale) if locale is not None else self.locale
        if not isinstance(data, Mapping):
            message = format_message(loc, "type", "_schema", expected="object")
            raise ValidationError({"_schema": [message]})
        cleaned, errors = self._validate_dict_sync(data, loc)
        if errors:
            raise ValidationError(errors)
        return cleaned

    async def validate_async(
        self, data: Mapping[str, _Any], *, locale: str | None = None
    ) -> dict[str, _Any]:
        """Like :meth:`validate` but supports async custom validators."""
        loc = normalize_locale(locale) if locale is not None else self.locale
        if not isinstance(data, Mapping):
            message = format_message(loc, "type", "_schema", expected="object")
            raise ValidationError({"_schema": [message]})
        cleaned, errors = await self._validate_dict_async(data, loc)
        if errors:
            raise ValidationError(errors)
        return cleaned

    def is_valid(self, data: Mapping[str, _Any], *, locale: str | None = None) -> bool:
        try:
            self.validate(data, locale=locale)
        except ValidationError:
            return False
        return True

    def errors(self, data: Mapping[str, _Any], *, locale: str | None = None) -> Errors:
        """Return the error map for ``data`` (empty dict when valid)."""
        try:
            self.validate(data, locale=locale)
        except ValidationError as exc:
            return exc.errors
        return {}

    def to_json_schema(self) -> dict[str, _Any]:
        schema: dict[str, _Any] = {
            "type": "object",
            "properties": {name: field.to_json_schema() for name, field in self.fields.items()},
        }
        required = [
            name
            for name, field in self.fields.items()
            if field.required and field.required_if is None and field.default is MISSING
        ]
        if required:
            schema["required"] = required
        if self.unknown == "raise":
            schema["additionalProperties"] = False
        elif self.unknown == "keep":
            schema["additionalProperties"] = True
        return schema


class Nested(Field):
    """A nested object validated by a :class:`Schema` or a field dict."""

    type_name = "object"
    json_type = "object"

    def __init__(
        self,
        schema: Schema | Mapping[str, Field],
        *,
        unknown: str | None = None,
        locale: str | None = None,
        **kwargs: _Any,
    ) -> None:
        super().__init__(**kwargs)
        if isinstance(schema, Schema):
            self.schema = schema
            if unknown is not None or locale is not None:
                self.schema = Schema(
                    schema.fields,
                    locale=locale or schema.locale,
                    unknown=unknown or schema.unknown,
                )
        else:
            self.schema = Schema(schema, locale=locale or "en", unknown=unknown or "ignore")

    def _convert(self, value: _Any, path: str, locale: str, errors: Errors) -> tuple[bool, _Any]:
        if not isinstance(value, Mapping):
            return self._fail(errors, path, locale, "type", expected=self.type_name)
        return True, value

    def _after_convert_sync(
        self, value: _Any, path: str, data: Mapping[str, _Any], locale: str, errors: Errors
    ) -> tuple[bool, _Any]:
        cleaned, nested_errors = self.schema._validate_dict_sync(value, locale, f"{path}.")
        for nested_path, messages in nested_errors.items():
            errors.setdefault(nested_path, []).extend(messages)
        return not nested_errors, cleaned

    async def _after_convert_async(
        self, value: _Any, path: str, data: Mapping[str, _Any], locale: str, errors: Errors
    ) -> tuple[bool, _Any]:
        cleaned, nested_errors = await self.schema._validate_dict_async(value, locale, f"{path}.")
        for nested_path, messages in nested_errors.items():
            errors.setdefault(nested_path, []).extend(messages)
        return not nested_errors, cleaned

    def to_json_schema(self) -> dict[str, _Any]:
        schema = self.schema.to_json_schema()
        if self.allow_none:
            schema["type"] = ["object", "null"]
        if self.choices is not None:
            schema["enum"] = list(self.choices)
        return schema


def _as_schema(
    schema_or_dict: Schema | Mapping[str, Field],
    locale: str | None,
    unknown: str,
) -> Schema:
    if isinstance(schema_or_dict, Schema):
        if locale is None and unknown == "ignore":
            return schema_or_dict
        return Schema(
            schema_or_dict.fields,
            locale=locale or schema_or_dict.locale,
            unknown=unknown if unknown != "ignore" else schema_or_dict.unknown,
        )
    return Schema(schema_or_dict, locale=locale or "en", unknown=unknown)


def validate(
    schema_or_dict: Schema | Mapping[str, Field],
    data: Mapping[str, _Any],
    *,
    locale: str | None = None,
    unknown: str = "ignore",
) -> dict[str, _Any]:
    """Validate ``data`` against a schema or a plain field dict."""
    return _as_schema(schema_or_dict, locale, unknown).validate(data)


async def validate_async(
    schema_or_dict: Schema | Mapping[str, Field],
    data: Mapping[str, _Any],
    *,
    locale: str | None = None,
    unknown: str = "ignore",
) -> dict[str, _Any]:
    """Async variant of :func:`validate` (supports async validators)."""
    return await _as_schema(schema_or_dict, locale, unknown).validate_async(data)


def _content_type(request: _Any) -> str:
    headers = getattr(request, "headers", None)
    if headers is None:
        return ""
    getter = getattr(headers, "get", None)
    if getter is None:
        return ""
    value = getter("content-type") or getter("Content-Type") or ""
    return str(value).lower()


async def validate_request(
    request: _Any,
    schema: Schema | Mapping[str, Field],
    *,
    locale: str | None = None,
) -> dict[str, _Any]:
    """Validate a duck-typed HTTP request body against ``schema``.

    The request needs ``headers.get`` plus ``await request.json()`` for
    JSON bodies or ``await request.form()`` (returning a mapping) for
    form/multipart bodies; without ``form()``, urlencoded bodies are
    parsed from ``await request.body()``.  Invalid JSON raises
    :class:`ValidationError` with a ``_body`` error.  Empty-string form
    values for optional fields are treated as missing.
    """
    resolved = _as_schema(schema, locale, "ignore")
    loc = resolved.locale
    content_type = _content_type(request)
    data: _Any
    is_form = False
    if "application/json" in content_type or "+json" in content_type or not content_type:
        try:
            data = await request.json()
        except Exception:
            message = format_message(loc, "invalid_json", "_body")
            raise ValidationError({"_body": [message]}) from None
    elif "form" in content_type:  # urlencoded or multipart
        is_form = True
        form = getattr(request, "form", None)
        if form is not None:
            try:
                data = dict(await form())
            except Exception:
                message = format_message(loc, "invalid_body", "_body")
                raise ValidationError({"_body": [message]}) from None
        elif "urlencoded" in content_type and hasattr(request, "body"):
            raw = await request.body()
            text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
            data = {}
            for key, value in parse_qsl(text, keep_blank_values=True):
                if key in data:
                    existing = data[key]
                    if isinstance(existing, list):
                        data[key] = [*existing, value]
                    else:
                        data[key] = [existing, value]
                else:
                    data[key] = value
        else:
            message = format_message(loc, "invalid_body", "_body")
            raise ValidationError({"_body": [message]})
    else:
        message = format_message(loc, "invalid_body", "_body")
        raise ValidationError({"_body": [message]})

    if not isinstance(data, Mapping):
        message = format_message(loc, "invalid_body", "_body")
        raise ValidationError({"_body": [message]})
    if is_form:
        data = {
            key: value
            for key, value in data.items()
            if not (
                value == ""
                and key in resolved.fields
                and not resolved.fields[key].is_required(data)
            )
        }
    return await resolved.validate_async(data)
