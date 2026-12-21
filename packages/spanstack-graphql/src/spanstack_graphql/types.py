"""GraphQL type system: scalars, enums, objects, inputs and wrappers.

Stdlib-only. Types are plain Python objects::

    User = ObjectType("User", {
        "id": Field(NonNull(ID)),
        "name": Field(String, resolver=lambda user, info: user["name"]),
        "friends": Field(List(lambda: User)),  # lazy refs allow recursion
    })
    Query = ObjectType("Query", {
        "user": Field(User, args={"id": Argument(NonNull(ID))},
                      resolver=lambda root, info, id: load_user(id)),
    })
    schema = Schema(query=Query)

A field value may also be a bare type (``"name": String``) or a
``(type, resolver)`` tuple. Without a resolver, the default resolver reads
a dict key / attribute of the parent value (calling it if callable).
"""

from __future__ import annotations

import inspect
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "ID",
    "Argument",
    "Boolean",
    "EnumType",
    "Field",
    "Float",
    "GraphQLError",
    "InputField",
    "InputObjectType",
    "Int",
    "List",
    "ListType",
    "NonNull",
    "NonNullType",
    "ObjectType",
    "ScalarType",
    "String",
    "coerce_input_value",
    "is_input_type",
    "is_non_null_type",
    "is_output_type",
    "named_type",
    "print_value",
    "type_str",
]

UNDEFINED = object()


class GraphQLError(Exception):
    """A parse, validation or execution error in GraphQL response shape."""

    def __init__(
        self,
        message: str,
        *,
        path: list[Any] | None = None,
        locations: list[dict[str, int]] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.path = path
        self.locations = locations

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"message": self.message}
        if self.locations:
            out["locations"] = self.locations
        if self.path is not None:
            out["path"] = self.path
        return out


def _resolve_ref(ref: Any) -> Any:
    """Resolve a lazy type reference (zero-arg callable returning a type)."""
    if isinstance(ref, (ScalarType, EnumType, ObjectType, InputObjectType, ListType, NonNullType)):
        return ref
    if callable(ref):
        return _resolve_ref(ref())
    raise TypeError(f"not a GraphQL type: {ref!r}")


class ScalarType:
    """A leaf type. ``serialize`` validates/converts resolver output;
    ``parse_value`` validates variable/argument input."""

    kind = "SCALAR"

    def __init__(
        self,
        name: str,
        *,
        serialize: Callable[[Any], Any] | None = None,
        parse_value: Callable[[Any], Any] | None = None,
        description: str | None = None,
    ) -> None:
        self.name = name
        self.description = description
        self._serialize = serialize or (lambda v: v)
        self._parse_value = parse_value or self._serialize

    def serialize(self, value: Any) -> Any:
        return self._serialize(value)

    def parse_value(self, value: Any) -> Any:
        return self._parse_value(value)

    def __call__(self) -> ScalarType:
        # Allow String() as well as String.
        return self

    def __repr__(self) -> str:
        return self.name


def _check_string(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError(f"expected String, got {type(value).__name__}")
    return value


def _check_int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"expected Int, got {value!r}")
    if not -(2**31) <= value < 2**31:
        raise ValueError(f"Int out of 32-bit range: {value}")
    return value


def _check_float(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"expected Float, got {value!r}")
    return float(value)


def _check_boolean(value: Any) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"expected Boolean, got {value!r}")
    return value


def _check_id(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError(f"expected ID, got {value!r}")
    return str(value)


String = ScalarType("String", serialize=_check_string, description="UTF-8 text.")
Int = ScalarType("Int", serialize=_check_int, description="Signed 32-bit integer.")
Float = ScalarType("Float", serialize=_check_float, description="Double-precision float.")
Boolean = ScalarType("Boolean", serialize=_check_boolean, description="true or false.")
ID = ScalarType("ID", serialize=_check_id, description="Unique identifier, serialized as String.")

BUILTIN_SCALARS = {t.name: t for t in (String, Int, Float, Boolean, ID)}


class EnumType:
    """Enum whose GraphQL names map to Python values (default: the name)."""

    kind = "ENUM"

    def __init__(
        self,
        name: str,
        values: Mapping[str, Any] | list[str] | tuple[str, ...],
        *,
        description: str | None = None,
    ) -> None:
        self.name = name
        self.description = description
        if isinstance(values, Mapping):
            self.values: dict[str, Any] = dict(values)
        else:
            self.values = {v: v for v in values}

    def serialize(self, value: Any) -> str:
        for name, internal in self.values.items():
            if internal == value and type(internal) is type(value):
                return name
        raise ValueError(f"{value!r} is not a value of enum {self.name}")

    def parse_value(self, value: Any) -> Any:
        if isinstance(value, str) and value in self.values:
            return self.values[value]
        raise ValueError(
            f"{value!r} is not a value of enum {self.name} "
            f"(expected one of: {', '.join(self.values)})"
        )

    def __repr__(self) -> str:
        return self.name


class ListType:
    kind = "LIST"

    def __init__(self, of_type: Any) -> None:
        self._of_type = of_type

    @property
    def of_type(self) -> Any:
        return _resolve_ref(self._of_type)

    def __repr__(self) -> str:
        return f"[{type_str(self.of_type)}]"


class NonNullType:
    kind = "NON_NULL"

    def __init__(self, of_type: Any) -> None:
        resolved = _resolve_ref(of_type)
        if isinstance(resolved, NonNullType):
            raise TypeError("NonNull cannot wrap NonNull")
        self._of_type = of_type

    @property
    def of_type(self) -> Any:
        return _resolve_ref(self._of_type)

    def __repr__(self) -> str:
        return f"{type_str(self.of_type)}!"


# GraphQL-style aliases (List(String), NonNull(ID)).
List = ListType
NonNull = NonNullType


@dataclass
class Argument:
    type: Any
    default: Any = UNDEFINED
    description: str | None = None

    @property
    def resolved_type(self) -> Any:
        return _resolve_ref(self.type)

    @property
    def has_default(self) -> bool:
        return self.default is not UNDEFINED

    @property
    def required(self) -> bool:
        return isinstance(self.resolved_type, NonNullType) and not self.has_default


@dataclass
class InputField:
    type: Any
    default: Any = UNDEFINED
    description: str | None = None

    @property
    def resolved_type(self) -> Any:
        return _resolve_ref(self.type)

    @property
    def has_default(self) -> bool:
        return self.default is not UNDEFINED

    @property
    def required(self) -> bool:
        return isinstance(self.resolved_type, NonNullType) and not self.has_default


@dataclass
class Field:
    type: Any
    args: Mapping[str, Any] = field(default_factory=dict)
    resolver: Callable[..., Any] | None = None
    description: str | None = None
    deprecation_reason: str | None = None

    @property
    def resolved_type(self) -> Any:
        return _resolve_ref(self.type)

    @property
    def arguments(self) -> dict[str, Argument]:
        out: dict[str, Argument] = {}
        for name, arg in self.args.items():
            out[name] = arg if isinstance(arg, Argument) else Argument(arg)
        return out


def _normalize_field(value: Any) -> Field:
    if isinstance(value, Field):
        return value
    if isinstance(value, tuple) and len(value) == 2:
        return Field(value[0], resolver=value[1])
    return Field(value)


class ObjectType:
    """An object type. ``fields`` may be a mapping or a zero-arg callable
    returning one (for self-referential types)."""

    kind = "OBJECT"

    def __init__(
        self,
        name: str,
        fields: Mapping[str, Any] | Callable[[], Mapping[str, Any]],
        *,
        description: str | None = None,
    ) -> None:
        self.name = name
        self.description = description
        self._fields = fields
        self._resolved: dict[str, Field] | None = None

    @property
    def fields(self) -> dict[str, Field]:
        if self._resolved is None:
            raw = self._fields() if callable(self._fields) else self._fields
            self._resolved = {name: _normalize_field(v) for name, v in raw.items()}
        return self._resolved

    def __repr__(self) -> str:
        return self.name


class InputObjectType:
    kind = "INPUT_OBJECT"

    def __init__(
        self,
        name: str,
        fields: Mapping[str, Any],
        *,
        description: str | None = None,
    ) -> None:
        self.name = name
        self.description = description
        self._fields = fields
        self._resolved: dict[str, InputField] | None = None

    @property
    def fields(self) -> dict[str, InputField]:
        if self._resolved is None:
            out: dict[str, InputField] = {}
            for name, value in self._fields.items():
                out[name] = value if isinstance(value, InputField) else InputField(value)
            self._resolved = out
        return self._resolved

    def __repr__(self) -> str:
        return self.name


def named_type(type_: Any) -> Any:
    type_ = _resolve_ref(type_)
    while isinstance(type_, (ListType, NonNullType)):
        type_ = type_.of_type
    return type_


def type_str(type_: Any) -> str:
    type_ = _resolve_ref(type_)
    if isinstance(type_, ListType):
        return f"[{type_str(type_.of_type)}]"
    if isinstance(type_, NonNullType):
        return f"{type_str(type_.of_type)}!"
    return str(type_.name)


def is_non_null_type(type_: Any) -> bool:
    return isinstance(_resolve_ref(type_), NonNullType)


def is_output_type(type_: Any) -> bool:
    return isinstance(named_type(type_), (ScalarType, EnumType, ObjectType))


def is_input_type(type_: Any) -> bool:
    return isinstance(named_type(type_), (ScalarType, EnumType, InputObjectType))


def coerce_input_value(value: Any, type_: Any, *, path: str = "value") -> Any:
    """Coerce a Python (variable/JSON) value to ``type_`` or raise ValueError."""
    type_ = _resolve_ref(type_)
    if isinstance(type_, NonNullType):
        if value is None:
            raise ValueError(f"{path} must not be null (type {type_str(type_)})")
        return coerce_input_value(value, type_.of_type, path=path)
    if value is None:
        return None
    if isinstance(type_, ListType):
        items = value if isinstance(value, (list, tuple)) else [value]
        return [
            coerce_input_value(item, type_.of_type, path=f"{path}[{i}]")
            for i, item in enumerate(items)
        ]
    if isinstance(type_, InputObjectType):
        if not isinstance(value, Mapping):
            raise ValueError(f"{path} must be an object of type {type_.name}")
        unknown = set(value) - set(type_.fields)
        if unknown:
            raise ValueError(
                f"{path} has unknown field(s) for {type_.name}: {', '.join(sorted(unknown))}"
            )
        out: dict[str, Any] = {}
        for name, input_field in type_.fields.items():
            if name in value:
                out[name] = coerce_input_value(
                    value[name], input_field.resolved_type, path=f"{path}.{name}"
                )
            elif input_field.has_default:
                out[name] = input_field.default
            elif input_field.required:
                raise ValueError(f"{path}.{name} is required (type {type_.name})")
        return out
    if isinstance(type_, (ScalarType, EnumType)):
        try:
            return type_.parse_value(value)
        except ValueError as exc:
            raise ValueError(f"{path}: {exc}") from exc
    raise ValueError(f"{path}: {type_str(type_)} is not an input type")


def print_value(value: Any) -> str:
    """Render a Python value as a GraphQL literal (for introspection)."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(print_value(v) for v in value) + "]"
    if isinstance(value, Mapping):
        inner = ", ".join(f"{k}: {print_value(v)}" for k, v in value.items())
        return "{" + inner + "}"
    return str(value)


def call_resolver(
    resolver: Callable[..., Any], parent: Any, info: Any, args: Mapping[str, Any]
) -> Any:
    """Invoke a resolver honouring the signature styles documented above."""
    try:
        params = list(inspect.signature(resolver).parameters.values())
    except (TypeError, ValueError):
        return resolver(parent, info, **args)
    positional = [
        p
        for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    has_var_kw = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params)
    names = {p.name for p in params}
    # Convention: resolver(parent, info, **args). The second positional
    # parameter receives info whatever it is named, unless it names an
    # argument (resolver(parent, some_arg)).
    filled: list[Any] = []
    filled_names: set[str] = set()
    if positional:
        first = positional[0]
        if first.name == "info":
            filled.append(info)
        elif first.name == "context":
            filled.append(info.context)
        elif first.name not in args:
            filled.append(parent)
        if filled:
            filled_names.add(first.name)
    if len(positional) > 1 and filled:
        second = positional[1]
        if second.name == "context":
            filled.append(info.context)
            filled_names.add(second.name)
        elif second.name not in args:
            filled.append(info)
            filled_names.add(second.name)
    kwargs: dict[str, Any] = {}
    if "info" in names and "info" not in filled_names:
        kwargs["info"] = info
    if "context" in names and "context" not in filled_names:
        kwargs["context"] = info.context
    for name, value in args.items():
        if name in filled_names:
            continue
        if has_var_kw or name in names:
            kwargs[name] = value
    return resolver(*filled, **kwargs)
