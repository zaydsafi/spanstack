"""MVC models: ORM models that validate on save.

``Model`` subclasses :class:`spanstack_orm.Model` (relationships, query
builder, soft deletes, events, mass-assignment guards all carry over)
and adds declarative validation through the class attribute ``rules``::

    class Post(Model):
        fillable = ["title", "body"]
        rules = {"title": "required|min:3|max:120", "body": "required"}

        title = StringField(max_length=120)
        body = TextField()

``rules`` may be a mapping of field name to a pipe-separated string
rule, to a :class:`spanstack_validation.Field`, or a ready-made
:class:`spanstack_validation.Schema`.  String rules understood:

``required`` / ``nullable`` / ``sometimes``, ``string``, ``email``,
``url``, ``integer``, ``number`` (alias ``numeric``), ``boolean``,
``min:n`` / ``max:n`` (string length for string-like fields, value for
numeric fields), and ``in:a,b,c`` (choices, coerced to the field type).
A field is optional unless ``required`` is present; optional fields
accept ``None``.  Unknown rules raise :class:`ValueError` when the
schema is built, so typos fail loudly instead of validating nothing.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from spanstack_orm import Model as _OrmModel
from spanstack_validation import (
    Boolean,
    Email,
    Field,
    Integer,
    Number,
    Schema,
    String,
    Url,
    ValidationError,
)

__all__ = ["Model", "parse_rules"]

# Bounded cache of schemas built from all-string rule mappings, keyed by
# the (field, rule) pairs.  Field/Schema rules are cached per model
# class instead (see Model.validation_schema).
_SCHEMA_CACHE: dict[tuple[tuple[str, str], ...], Schema] = {}
_SCHEMA_CACHE_LIMIT = 128

_TYPE_RULES = {"string", "email", "url", "integer", "number", "numeric", "boolean"}


def _parse_number(text: str, rule: str, field: str) -> float:
    try:
        return float(text)
    except ValueError:
        raise ValueError(
            f"invalid rule {rule!r} for field {field!r}: expected a number after ':'"
        ) from None


def _field_from_string_rules(field: str, rule_string: str) -> Field:
    tokens = [token.strip() for token in rule_string.split("|") if token.strip()]
    required = False
    nullable = False
    type_rule: str | None = None
    minimum: float | None = None
    maximum: float | None = None
    choices: list[str] | None = None
    for token in tokens:
        name, _, argument = token.partition(":")
        name = name.strip().lower()
        argument = argument.strip()
        if name == "required":
            required = True
        elif name in ("nullable", "sometimes"):
            nullable = True
        elif name in _TYPE_RULES:
            if type_rule is not None and type_rule != name:
                raise ValueError(
                    f"conflicting type rules {type_rule!r} and {name!r} for field {field!r}"
                )
            type_rule = name
        elif name == "min":
            minimum = _parse_number(argument, token, field)
        elif name == "max":
            maximum = _parse_number(argument, token, field)
        elif name == "in":
            choices = [choice.strip() for choice in argument.split(",") if choice.strip() != ""]
            if not choices:
                raise ValueError(f"rule 'in:' for field {field!r} needs at least one choice")
        else:
            raise ValueError(f"unknown validation rule {name!r} for field {field!r}")

    # Optional fields accept None (a model attribute defaults to None);
    # a required field rejects it through the normal required check.
    kwargs: dict[str, Any] = {"required": required, "allow_none": nullable or not required}
    if type_rule in ("integer", "number", "numeric"):
        numeric_kwargs: dict[str, Any] = dict(kwargs)
        if minimum is not None:
            numeric_kwargs["min_value"] = minimum
        if maximum is not None:
            numeric_kwargs["max_value"] = maximum
        if choices is not None:
            convert = int if type_rule == "integer" else float
            try:
                numeric_kwargs["choices"] = [convert(choice) for choice in choices]
            except ValueError:
                raise ValueError(
                    f"'in:' choices for numeric field {field!r} must be numbers: {choices!r}"
                ) from None
        return Integer(**numeric_kwargs) if type_rule == "integer" else Number(**numeric_kwargs)
    if type_rule == "boolean":
        if minimum is not None or maximum is not None:
            raise ValueError(f"min/max do not apply to boolean field {field!r}")
        if choices is not None:
            kwargs["choices"] = [choice.lower() in ("true", "1", "yes", "on") for choice in choices]
        return Boolean(**kwargs)

    string_kwargs: dict[str, Any] = dict(kwargs)
    if minimum is not None:
        string_kwargs["min_length"] = int(minimum)
    if maximum is not None:
        string_kwargs["max_length"] = int(maximum)
    if choices is not None:
        string_kwargs["choices"] = choices
    if type_rule == "email":
        return Email(**string_kwargs)
    if type_rule == "url":
        return Url(**string_kwargs)
    return String(**string_kwargs)


def parse_rules(rules: Schema | Mapping[str, str | Field] | None) -> Schema:
    """Convert ``rules`` (string rules / Fields / Schema) to a Schema.

    ``None`` and empty mappings become an empty schema that validates
    anything.  Schemas built from all-string mappings are cached.
    """
    if rules is None:
        return Schema({})
    if isinstance(rules, Schema):
        return rules
    if not isinstance(rules, Mapping):
        raise TypeError(
            "rules must be a Schema or a mapping of field name to a string "
            f"rule or validation Field, got {type(rules).__name__}"
        )
    if all(isinstance(rule, str) for rule in rules.values()):
        key: tuple[tuple[str, str], ...] = tuple(
            sorted((str(name), str(rule)) for name, rule in rules.items())
        )
        cached = _SCHEMA_CACHE.get(key)
        if cached is not None:
            return cached
        schema = Schema(
            {
                str(name): _field_from_string_rules(str(name), str(rule))
                for name, rule in rules.items()
            }
        )
        if len(_SCHEMA_CACHE) >= _SCHEMA_CACHE_LIMIT:
            _SCHEMA_CACHE.clear()
        _SCHEMA_CACHE[key] = schema
        return schema
    fields: dict[str, Field] = {}
    for name, rule in rules.items():
        if isinstance(rule, Field):
            fields[str(name)] = rule
        elif isinstance(rule, str):
            fields[str(name)] = _field_from_string_rules(str(name), rule)
        else:
            raise TypeError(
                f"rule for field {name!r} must be a string or validation Field, "
                f"got {type(rule).__name__}"
            )
    return Schema(fields)


class Model(_OrmModel):
    """An ORM model with validation on save and MVC conveniences."""

    validate_on_save: bool = True
    rules: Schema | Mapping[str, str | Field] | None = None
    route_key_name: str = "id"

    def __init__(self, **kwargs: Any) -> None:
        object.__setattr__(self, "_errors", {})
        super().__init__(**kwargs)

    # -- validation ---------------------------------------------------------
    @classmethod
    def validation_schema(cls) -> Schema:
        """The Schema for ``cls.rules``, built once and cached per class."""
        rules = cls.rules
        cached = cls.__dict__.get("_mvc_schema_cache")
        if cached is not None and cached[0] is rules:
            return cached[1]
        schema = parse_rules(rules)
        cls._mvc_schema_cache = (rules, schema)  # type: ignore[attr-defined]
        return schema

    def validate(self) -> bool:
        """Validate current field values against ``rules``.

        Returns ``True`` when valid (cleaned/coerced values are written
        back, cast through the ORM fields); raises
        :class:`spanstack_validation.ValidationError` otherwise and
        records the messages for :meth:`errors`.
        """
        schema = type(self).validation_schema()
        if not schema.fields:
            object.__setattr__(self, "_errors", {})
            return True
        data: dict[str, Any] = {}
        for name, field in schema.fields.items():
            value = self._values.get(name)
            # A missing optional value is absent, not a type error.
            if value is None and not field.is_required(self._values):
                continue
            data[name] = value
        try:
            cleaned = schema.validate(data)
        except ValidationError as exc:
            object.__setattr__(self, "_errors", exc.errors)
            raise
        object.__setattr__(self, "_errors", {})
        for key, value in cleaned.items():
            if key in type(self)._fields and value is not None:
                self._values[key] = type(self)._fields[key].cast(value)
        return True

    def errors(self) -> dict[str, list[str]]:
        """Validation errors from the last :meth:`validate` (``{}`` if ok)."""
        return {name: list(messages) for name, messages in getattr(self, "_errors", {}).items()}

    def is_valid(self) -> bool:
        """True when :meth:`validate` passes; errors land in :meth:`errors`."""
        try:
            return self.validate()
        except ValidationError:
            return False

    # -- creation / lookup ----------------------------------------------------
    @classmethod
    def create_validated(cls, data: Mapping[str, Any] | None = None, **kwargs: Any) -> Model:
        """Mass-assign (fillable/guarded respected), validate, and save.

        Raises ``MassAssignmentError`` for non-fillable keys and
        ``ValidationError`` for invalid data; nothing is persisted in
        either case.
        """
        values = {**dict(data or {}), **kwargs}
        model = cls(**values)
        model.validate()
        model.save()
        return model

    @classmethod
    def all(cls) -> list[Model]:  # type: ignore[override]
        return cls.query().get()

    @classmethod
    def find_or_fail(cls, pk: Any) -> Model:  # type: ignore[override]
        return super().find_or_fail(pk)  # type: ignore[return-value]

    @classmethod
    def paginate(cls, page: int = 1, per_page: int = 15) -> dict[str, Any]:
        """One page of models ordered by primary key.

        Returns the query paginator dict: ``data``/``total``/``page``/
        ``per_page``/``pages``/``has_next``/``has_previous``.  Page and
        per-page are clamped to at least 1 so raw query-string values
        are safe to pass.
        """
        page = max(1, int(page))
        per_page = max(1, int(per_page))
        return cls.query().order_by(cls._pk_name).paginate(page=page, per_page=per_page)

    # -- serialization / route binding -----------------------------------------
    def to_dict(self, include_relations: bool = False) -> dict[str, Any]:
        return super().to_dict(include_relations=include_relations)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Model:
        """Rebuild a model from :meth:`to_dict` output (known fields only).

        This is a trusted round-trip helper: it sets fields directly,
        including the primary key and timestamps, so it must not be fed
        raw request data — use :meth:`create_validated` for that, which
        respects fillable/guarded.  Unknown keys are ignored.  A model
        with a primary key is marked as existing, so ``save()`` updates
        rather than inserts.
        """
        model = cls.__new__(cls)
        object.__setattr__(model, "_values", {})
        object.__setattr__(model, "_original", {})
        object.__setattr__(model, "_relations", {})
        object.__setattr__(model, "_exists", False)
        object.__setattr__(model, "pivot", None)
        object.__setattr__(model, "_errors", {})
        for name, field in cls._fields.items():
            model._values[name] = field.default_value()
        for name, value in data.items():
            if name in cls._fields:
                setattr(model, name, value)
        model._original = dict(model._values)
        model._exists = model.pk is not None
        return model

    def get_route_key_name(self) -> str:
        return type(self).route_key_name

    def get_route_key(self) -> Any:
        """The value identifying this model in URLs (``route_key_name``)."""
        return self._values.get(type(self).route_key_name)
