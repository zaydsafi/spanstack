"""Schema, validation and execution (sync + async resolvers).

    schema = Schema(query=Query, mutation=Mutation)
    result = await schema.execute("{ user(id: 1) { name } }", context={...})
    result.to_dict()  # {"data": {...}} / {"errors": [...]}

Supported: aliases, variables + defaults, named/inline fragments,
``@skip``/``@include``, mutations (serial), partial data with field
errors + paths, NonNull bubbling, and an introspection subset
(``__typename`` everywhere, ``__schema`` / ``__type`` on the query root).
Not supported: subscriptions, interfaces/unions, SDL, ``@defer``/``@stream``.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from spanstack_graphql.parser import (
    DirectiveNode,
    Document,
    EnumValue,
    FieldNode,
    FragmentSpread,
    InlineFragment,
    OperationDefinition,
    Variable,
    parse,
    parse_type_ref,
)
from spanstack_graphql.types import (
    BUILTIN_SCALARS,
    Argument,
    Boolean,
    EnumType,
    Field,
    GraphQLError,
    InputObjectType,
    ListType,
    NonNullType,
    ObjectType,
    ScalarType,
    String,
    call_resolver,
    coerce_input_value,
    is_input_type,
    named_type,
    print_value,
    type_str,
)

__all__ = ["ExecutionResult", "ResolveInfo", "Schema", "execute", "execute_sync"]


@dataclass
class ResolveInfo:
    field_name: str
    parent_type: ObjectType
    context: Any
    schema: Schema
    path: list[Any]
    variables: dict[str, Any]
    operation: OperationDefinition


@dataclass
class ExecutionResult:
    data: dict[str, Any] | None = None
    errors: list[GraphQLError] = field(default_factory=list)
    # True when execution ran (data key present even if null from bubbling);
    # False for parse/validation/request errors (no data key, per spec).
    executed: bool = False

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.executed:
            out["data"] = self.data
        if self.errors:
            out["errors"] = [e.to_dict() for e in self.errors]
        return out


class _NullBubble(Exception):
    """Internal: a NonNull position resolved to null; error already recorded."""


class Schema:
    """A GraphQL schema rooted at query (and optional mutation) types."""

    def __init__(
        self,
        query: ObjectType,
        mutation: ObjectType | None = None,
        *,
        types: list[Any] | tuple[Any, ...] = (),
        description: str | None = None,
    ) -> None:
        self.query_type = query
        self.mutation_type = mutation
        self.description = description
        self._extra_types = list(types)
        self._type_map: dict[str, Any] | None = None
        self._introspection: dict[str, ObjectType] | None = None

    # -- type collection ------------------------------------------------
    @property
    def type_map(self) -> dict[str, Any]:
        if self._type_map is None:
            collected: dict[str, Any] = {}

            def visit(type_: Any) -> None:
                named = named_type(type_)
                if named.name in collected:
                    return
                collected[named.name] = named
                if isinstance(named, ObjectType):
                    for fld in named.fields.values():
                        visit(fld.resolved_type)
                        for arg in fld.arguments.values():
                            visit(arg.resolved_type)
                elif isinstance(named, InputObjectType):
                    for input_field in named.fields.values():
                        visit(input_field.resolved_type)

            visit(self.query_type)
            if self.mutation_type is not None:
                visit(self.mutation_type)
            for extra in self._extra_types:
                visit(extra)
            # Directive argument + introspection basics are always present.
            for scalar in (String, Boolean):
                collected.setdefault(scalar.name, scalar)
            for name, type_ in self.introspection_types.items():
                collected.setdefault(name, type_)
            self._type_map = collected
        return self._type_map

    def get_type(self, name: str) -> Any | None:
        return self.type_map.get(name)

    # -- execution entry points -----------------------------------------
    async def execute(
        self,
        query: str,
        variables: Mapping[str, Any] | None = None,
        operation_name: str | None = None,
        *,
        context: Any = None,
        root_value: Any = None,
    ) -> ExecutionResult:
        try:
            document = parse(query)
        except GraphQLError as exc:
            return ExecutionResult(errors=[exc])
        operation, error = _select_operation(document, operation_name)
        if error is not None or operation is None:
            return ExecutionResult(errors=[error] if error else [])
        errors = _validate(self, document, operation)
        if errors:
            return ExecutionResult(errors=errors)
        coerced_vars, var_errors = _coerce_variables(self, operation, variables or {})
        if var_errors:
            return ExecutionResult(errors=var_errors)
        root_type = self.mutation_type if operation.operation == "mutation" else self.query_type
        assert root_type is not None  # validation guarantees this
        executor = _Executor(self, document, operation, coerced_vars, context)
        try:
            data = await executor.execute_selection_set(
                root_type, root_value, operation.selection_set, []
            )
        except _NullBubble:
            data = None
        return ExecutionResult(data=data, errors=executor.errors, executed=True)

    def execute_sync(self, query: str, *args: Any, **kwargs: Any) -> ExecutionResult:
        """Synchronous wrapper. Raises RuntimeError inside a running loop
        (use ``await schema.execute(...)`` there)."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self.execute(query, *args, **kwargs))
        raise RuntimeError(
            "execute_sync cannot run inside an event loop; await schema.execute(...)"
        )

    # -- introspection types (built lazily; resolvers read repr dicts) ---
    @property
    def introspection_types(self) -> dict[str, ObjectType]:
        if self._introspection is None:
            self._introspection = _build_introspection_types(self)
        return self._introspection

    def introspection_fields(self) -> dict[str, Field]:
        """``__schema`` / ``__type`` fields injected on the query root."""
        types = self.introspection_types
        return {
            "__schema": Field(
                types["__Schema"],
                resolver=lambda root, info: {"_schema": info.schema},
            ),
            "__type": Field(
                types["__Type"],
                args={"name": _non_null_string_arg()},
                resolver=lambda root, info, name: (
                    {"_type": info.schema.get_type(name)}
                    if info.schema.get_type(name) is not None
                    else None
                ),
            ),
        }


def _non_null_string_arg() -> Argument:
    return Argument(NonNullType(String))


async def execute(schema: Schema, query: str, **kwargs: Any) -> ExecutionResult:
    return await schema.execute(query, **kwargs)


def execute_sync(schema: Schema, query: str, **kwargs: Any) -> ExecutionResult:
    return schema.execute_sync(query, **kwargs)


def _select_operation(
    document: Document, operation_name: str | None
) -> tuple[OperationDefinition | None, GraphQLError | None]:
    if operation_name is None:
        if len(document.operations) == 1:
            return document.operations[0], None
        return None, GraphQLError(
            "Must provide operation name if query contains multiple operations."
        )
    for operation in document.operations:
        if operation.name == operation_name:
            return operation, None
    return None, GraphQLError(f"Unknown operation named {operation_name!r}.")


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

_DIRECTIVES = {"skip", "include"}


def _loc(node: Any) -> list[dict[str, int]]:
    return [{"line": getattr(node, "line", 1), "column": getattr(node, "column", 1)}]


def _validate(
    schema: Schema, document: Document, operation: OperationDefinition
) -> list[GraphQLError]:
    errors: list[GraphQLError] = []
    if operation.operation == "subscription":
        errors.append(GraphQLError("Subscriptions are not supported.", locations=_loc(operation)))
        return errors
    if operation.operation == "mutation" and schema.mutation_type is None:
        errors.append(
            GraphQLError("Schema is not configured for mutations.", locations=_loc(operation))
        )
        return errors
    root_type = schema.mutation_type if operation.operation == "mutation" else schema.query_type
    assert root_type is not None

    # Variable definitions: known input types, no duplicates, valid defaults.
    defined_vars: dict[str, Any] = {}
    for var_def in operation.variable_definitions:
        if var_def.name in defined_vars:
            errors.append(GraphQLError(f"Variable ${var_def.name} is defined more than once."))
            continue
        resolved = _resolve_type_ref(schema, var_def.type_name)
        if resolved is None:
            errors.append(
                GraphQLError(f"Variable ${var_def.name} has unknown type {var_def.type_name!r}.")
            )
            continue
        if not is_input_type(resolved):
            errors.append(
                GraphQLError(
                    f"Variable ${var_def.name} type {var_def.type_name} is not an input type."
                )
            )
            continue
        defined_vars[var_def.name] = resolved
        if var_def.has_default:
            literal = _literal_value(var_def.default)
            try:
                coerce_input_value(literal, resolved, path=f"${var_def.name}")
            except ValueError as exc:
                errors.append(GraphQLError(f"Invalid default for variable: {exc}"))
        _validate_directives(var_def.directives, errors, defined_vars)

    _validate_directives(operation.directives, errors, defined_vars)

    # Fragment cycles + unknown type conditions (all fragments, used or not
    # for type conditions; cycles only matter when reachable, but checking
    # all is stricter and simpler to reason about).
    for fragment in document.fragments.values():
        condition = schema.get_type(fragment.type_condition)
        if condition is None:
            errors.append(
                GraphQLError(
                    f"Unknown type {fragment.type_condition!r} in fragment {fragment.name!r}.",
                    locations=_loc(fragment),
                )
            )
        elif not isinstance(condition, ObjectType):
            errors.append(
                GraphQLError(
                    f"Fragment {fragment.name!r} cannot condition on non-object type "
                    f"{fragment.type_condition!r}.",
                    locations=_loc(fragment),
                )
            )
    _check_fragment_cycles(document, errors)

    used_vars: set[str] = set()
    visited_fragments: set[str] = set()
    _validate_selection_set(
        schema,
        document,
        root_type,
        operation.selection_set,
        errors,
        defined_vars,
        used_vars,
        visited_fragments,
        is_root=operation.operation == "query",
    )
    for name in sorted(used_vars - set(defined_vars)):
        errors.append(GraphQLError(f"Variable ${name} is not defined."))
    return errors


def _resolve_type_ref(schema: Schema, rendered: str) -> Any | None:
    def build(node: Any) -> Any | None:
        kind, inner = node
        if kind == "NAMED":
            return schema.get_type(inner) or BUILTIN_SCALARS.get(inner)
        resolved_inner = build(inner)
        if resolved_inner is None:
            return None
        return ListType(resolved_inner) if kind == "LIST" else NonNullType(resolved_inner)

    try:
        return build(parse_type_ref(rendered))
    except GraphQLError:
        return None


def _check_fragment_cycles(document: Document, errors: list[GraphQLError]) -> None:
    def spreads(selection_set: list[Any]) -> list[str]:
        names: list[str] = []
        for node in selection_set:
            if isinstance(node, FragmentSpread):
                names.append(node.name)
            elif isinstance(node, (InlineFragment, FieldNode)):
                names.extend(spreads(node.selection_set))
        return names

    state: dict[str, int] = {}  # 1 = in stack, 2 = done

    def visit(name: str, trail: list[str]) -> None:
        if state.get(name) == 2:
            return
        if state.get(name) == 1:
            cycle = " -> ".join([*trail[trail.index(name) :], name])
            errors.append(GraphQLError(f"Fragment cycle detected: {cycle}."))
            return
        fragment = document.fragments.get(name)
        if fragment is None:
            return
        state[name] = 1
        for child in spreads(fragment.selection_set):
            visit(child, [*trail, name])
        state[name] = 2

    for name in document.fragments:
        visit(name, [])


def _validate_directives(
    directives: list[DirectiveNode],
    errors: list[GraphQLError],
    defined_vars: Mapping[str, Any],
    used_vars: set[str] | None = None,
) -> None:
    for directive in directives:
        if directive.name not in _DIRECTIVES:
            errors.append(
                GraphQLError(f"Unknown directive @{directive.name}.", locations=_loc(directive))
            )
            continue
        for arg_name in directive.arguments:
            if arg_name != "if":
                errors.append(
                    GraphQLError(
                        f"Unknown argument {arg_name!r} on directive @{directive.name}.",
                        locations=_loc(directive),
                    )
                )
        if "if" not in directive.arguments:
            errors.append(
                GraphQLError(
                    f"Directive @{directive.name} requires argument 'if'.",
                    locations=_loc(directive),
                )
            )
        else:
            value = directive.arguments["if"]
            _collect_variables(value, used_vars)
            if not isinstance(value, Variable) and not isinstance(value, bool):
                errors.append(
                    GraphQLError(
                        f"Argument 'if' on directive @{directive.name} must be Boolean.",
                        locations=_loc(directive),
                    )
                )


def _collect_variables(value: Any, used_vars: set[str] | None) -> None:
    if used_vars is None:
        return
    if isinstance(value, Variable):
        used_vars.add(value.name)
    elif isinstance(value, list):
        for item in value:
            _collect_variables(item, used_vars)
    elif isinstance(value, dict):
        for item in value.values():
            _collect_variables(item, used_vars)


def _validate_selection_set(
    schema: Schema,
    document: Document,
    parent_type: ObjectType,
    selection_set: list[Any],
    errors: list[GraphQLError],
    defined_vars: Mapping[str, Any],
    used_vars: set[str],
    visited_fragments: set[str],
    *,
    is_root: bool = False,
) -> None:
    seen_keys: dict[str, FieldNode] = {}
    for node in selection_set:
        if isinstance(node, FragmentSpread):
            _validate_directives(node.directives, errors, defined_vars, used_vars)
            fragment = document.fragments.get(node.name)
            if fragment is None:
                errors.append(
                    GraphQLError(f"Unknown fragment {node.name!r}.", locations=_loc(node))
                )
                continue
            if node.name in visited_fragments:
                continue
            visited_fragments.add(node.name)
            condition = schema.get_type(fragment.type_condition)
            if isinstance(condition, ObjectType):
                _validate_selection_set(
                    schema,
                    document,
                    condition,
                    fragment.selection_set,
                    errors,
                    defined_vars,
                    used_vars,
                    visited_fragments,
                )
            continue
        if isinstance(node, InlineFragment):
            _validate_directives(node.directives, errors, defined_vars, used_vars)
            if node.type_condition is None:
                target = parent_type
            else:
                condition = schema.get_type(node.type_condition)
                if condition is None:
                    errors.append(
                        GraphQLError(
                            f"Unknown type {node.type_condition!r} in inline fragment.",
                            locations=_loc(node),
                        )
                    )
                    continue
                if not isinstance(condition, ObjectType):
                    errors.append(
                        GraphQLError(
                            f"Inline fragment cannot condition on non-object type "
                            f"{node.type_condition!r}.",
                            locations=_loc(node),
                        )
                    )
                    continue
                target = condition
            _validate_selection_set(
                schema,
                document,
                target,
                node.selection_set,
                errors,
                defined_vars,
                used_vars,
                visited_fragments,
            )
            continue

        # FieldNode
        _validate_directives(node.directives, errors, defined_vars, used_vars)
        previous = seen_keys.get(node.response_key)
        if previous is not None and (
            previous.name != node.name
            or _arguments_repr(previous.arguments) != _arguments_repr(node.arguments)
        ):
            errors.append(
                GraphQLError(
                    f"Fields {node.response_key!r} conflict: different field or arguments.",
                    locations=_loc(node),
                )
            )
        seen_keys.setdefault(node.response_key, node)

        if node.name == "__typename":
            if node.arguments:
                errors.append(GraphQLError("__typename takes no arguments.", locations=_loc(node)))
            if node.selection_set:
                errors.append(
                    GraphQLError("__typename must not have a selection set.", locations=_loc(node))
                )
            continue
        fields = dict(parent_type.fields)
        if is_root:
            fields.update(schema.introspection_fields())
        field_def = fields.get(node.name)
        if field_def is None:
            errors.append(
                GraphQLError(
                    f"Cannot query field {node.name!r} on type {parent_type.name!r}.",
                    locations=_loc(node),
                )
            )
            continue
        _validate_arguments(node, field_def, parent_type, errors, used_vars)
        named = named_type(field_def.resolved_type)
        if isinstance(named, ObjectType):
            if not node.selection_set:
                errors.append(
                    GraphQLError(
                        f"Field {node.name!r} of type {type_str(field_def.resolved_type)} "
                        "must have a selection set.",
                        locations=_loc(node),
                    )
                )
            else:
                _validate_selection_set(
                    schema,
                    document,
                    named,
                    node.selection_set,
                    errors,
                    defined_vars,
                    used_vars,
                    visited_fragments,
                )
        elif node.selection_set:
            errors.append(
                GraphQLError(
                    f"Field {node.name!r} of type {type_str(field_def.resolved_type)} "
                    "must not have a selection set.",
                    locations=_loc(node),
                )
            )


def _validate_arguments(
    node: FieldNode,
    field_def: Field,
    parent_type: ObjectType,
    errors: list[GraphQLError],
    used_vars: set[str],
) -> None:
    arguments = field_def.arguments
    for arg_name, value in node.arguments.items():
        _collect_variables(value, used_vars)
        if arg_name not in arguments:
            errors.append(
                GraphQLError(
                    f"Unknown argument {arg_name!r} on field {parent_type.name}.{node.name}.",
                    locations=_loc(node),
                )
            )
            continue
        if not isinstance(value, Variable):
            try:
                coerce_input_value(
                    _literal_value(value),
                    arguments[arg_name].resolved_type,
                    path=f"argument {arg_name!r}",
                )
            except ValueError as exc:
                errors.append(GraphQLError(str(exc), locations=_loc(node)))
    for arg_name, argument in arguments.items():
        if argument.required and arg_name not in node.arguments:
            errors.append(
                GraphQLError(
                    f"Field {node.name!r} argument {arg_name!r} of type "
                    f"{type_str(argument.resolved_type)} is required.",
                    locations=_loc(node),
                )
            )


def _arguments_repr(arguments: Mapping[str, Any]) -> str:
    return repr(sorted((k, _literal_value(v)) for k, v in arguments.items()))


def _literal_value(value: Any) -> Any:
    """Convert an AST literal to a Python value (enum -> its name)."""
    if isinstance(value, EnumValue):
        return value.name
    if isinstance(value, Variable):
        return ("$", value.name)
    if isinstance(value, list):
        return [_literal_value(v) for v in value]
    if isinstance(value, dict):
        return {k: _literal_value(v) for k, v in value.items()}
    return value


def _coerce_variables(
    schema: Schema, operation: OperationDefinition, provided: Mapping[str, Any]
) -> tuple[dict[str, Any], list[GraphQLError]]:
    coerced: dict[str, Any] = {}
    errors: list[GraphQLError] = []
    for var_def in operation.variable_definitions:
        type_ = _resolve_type_ref(schema, var_def.type_name)
        if type_ is None:
            continue  # already reported in validation
        if var_def.name in provided and provided[var_def.name] is not None:
            try:
                coerced[var_def.name] = coerce_input_value(
                    provided[var_def.name], type_, path=f"${var_def.name}"
                )
            except ValueError as exc:
                errors.append(GraphQLError(f"Variable {exc}"))
        elif var_def.name in provided and provided[var_def.name] is None:
            if isinstance(type_, NonNullType):
                errors.append(
                    GraphQLError(
                        f"Variable ${var_def.name} of non-null type "
                        f"{var_def.type_name} must not be null."
                    )
                )
            else:
                coerced[var_def.name] = None
        elif var_def.has_default:
            coerced[var_def.name] = coerce_input_value(
                _literal_value(var_def.default), type_, path=f"${var_def.name}"
            )
        elif isinstance(type_, NonNullType):
            errors.append(
                GraphQLError(
                    f"Variable ${var_def.name} of required type "
                    f"{var_def.type_name} was not provided."
                )
            )
    return coerced, errors


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------


class _Executor:
    def __init__(
        self,
        schema: Schema,
        document: Document,
        operation: OperationDefinition,
        variables: dict[str, Any],
        context: Any,
    ) -> None:
        self.schema = schema
        self.document = document
        self.operation = operation
        self.variables = variables
        self.context = context
        self.errors: list[GraphQLError] = []

    def _directives_allow(self, directives: list[DirectiveNode]) -> bool:
        for directive in directives:
            value = self._value(directive.arguments.get("if"))
            if directive.name == "skip" and value is True:
                return False
            if directive.name == "include" and value is not True:
                return False
        return True

    def _value(self, value: Any) -> Any:
        if isinstance(value, Variable):
            return self.variables.get(value.name)
        if isinstance(value, EnumValue):
            return value.name
        if isinstance(value, list):
            return [self._value(v) for v in value]
        if isinstance(value, dict):
            return {k: self._value(v) for k, v in value.items()}
        return value

    def _collect_fields(
        self,
        parent_type: ObjectType,
        selection_set: list[Any],
        visited: set[str] | None = None,
    ) -> dict[str, list[FieldNode]]:
        visited = visited if visited is not None else set()
        grouped: dict[str, list[FieldNode]] = {}
        for node in selection_set:
            if isinstance(node, FieldNode):
                if self._directives_allow(node.directives):
                    grouped.setdefault(node.response_key, []).append(node)
            elif isinstance(node, InlineFragment):
                if not self._directives_allow(node.directives):
                    continue
                if node.type_condition and node.type_condition != parent_type.name:
                    continue
                for key, nodes in self._collect_fields(
                    parent_type, node.selection_set, visited
                ).items():
                    grouped.setdefault(key, []).extend(nodes)
            elif isinstance(node, FragmentSpread):
                if node.name in visited or not self._directives_allow(node.directives):
                    continue
                fragment = self.document.fragments.get(node.name)
                if fragment is None or fragment.type_condition != parent_type.name:
                    continue
                visited.add(node.name)
                for key, nodes in self._collect_fields(
                    parent_type, fragment.selection_set, visited
                ).items():
                    grouped.setdefault(key, []).extend(nodes)
        return grouped

    async def execute_selection_set(
        self,
        parent_type: ObjectType,
        parent: Any,
        selection_set: list[Any],
        path: list[Any],
    ) -> dict[str, Any]:
        grouped = self._collect_fields(parent_type, selection_set)
        result: dict[str, Any] = {}
        is_query_root = (
            parent_type is self.schema.query_type and self.operation.operation == "query"
        )
        for response_key, nodes in grouped.items():
            node = nodes[0]
            field_path = [*path, response_key]
            if node.name == "__typename":
                result[response_key] = parent_type.name
                continue
            fields = dict(parent_type.fields)
            if is_query_root:
                fields.update(self.schema.introspection_fields())
            field_def = fields[node.name]
            merged_selection: list[Any] = []
            for merged in nodes:
                merged_selection.extend(merged.selection_set)
            info = ResolveInfo(
                field_name=node.name,
                parent_type=parent_type,
                context=self.context,
                schema=self.schema,
                path=field_path,
                variables=self.variables,
                operation=self.operation,
            )
            try:
                args = self._coerce_arguments(node, field_def)
                resolved = await self._resolve_field(field_def, parent, info, args)
                result[response_key] = await self._complete_value(
                    field_def.resolved_type, resolved, merged_selection, field_path, info
                )
            except _NullBubble:
                if isinstance(field_def.resolved_type, NonNullType):
                    raise
                result[response_key] = None
            except Exception as exc:  # resolver / argument errors -> field error
                self.errors.append(GraphQLError(str(exc) or type(exc).__name__, path=field_path))
                if isinstance(field_def.resolved_type, NonNullType):
                    raise _NullBubble from exc
                result[response_key] = None
        return result

    def _coerce_arguments(self, node: FieldNode, field_def: Field) -> dict[str, Any]:
        args: dict[str, Any] = {}
        for name, argument in field_def.arguments.items():
            if name in node.arguments:
                raw = node.arguments[name]
                if isinstance(raw, Variable) and raw.name not in self.variables:
                    if argument.has_default:
                        args[name] = argument.default
                    elif argument.required:
                        raise GraphQLError(
                            f"Argument {name!r} of required type "
                            f"{type_str(argument.resolved_type)} was not provided."
                        )
                    continue
                if isinstance(raw, Variable):
                    # Variable values were coerced against their declared
                    # type already (enums/input objects are internal values).
                    args[name] = self.variables[raw.name]
                else:
                    args[name] = coerce_input_value(
                        self._value(raw),
                        argument.resolved_type,
                        path=f"argument {name!r}",
                    )
            elif argument.has_default:
                args[name] = argument.default
            elif argument.required:
                raise GraphQLError(
                    f"Argument {name!r} of required type "
                    f"{type_str(argument.resolved_type)} was not provided."
                )
        return args

    async def _resolve_field(
        self, field_def: Field, parent: Any, info: ResolveInfo, args: dict[str, Any]
    ) -> Any:
        if field_def.resolver is not None:
            value = call_resolver(field_def.resolver, parent, info, args)
        else:
            value = _default_resolve(parent, info.field_name, info, args)
        if inspect.isawaitable(value):
            value = await value
        return value

    async def _complete_value(
        self,
        type_: Any,
        value: Any,
        selection_set: list[Any],
        path: list[Any],
        info: ResolveInfo,
    ) -> Any:
        if isinstance(type_, NonNullType):
            errors_before = len(self.errors)
            completed = await self._complete_value(type_.of_type, value, selection_set, path, info)
            if completed is None:
                if len(self.errors) > errors_before:
                    raise _NullBubble
                self.errors.append(
                    GraphQLError(
                        f"Cannot return null for non-nullable field "
                        f"{info.parent_type.name}.{info.field_name}.",
                        path=path,
                    )
                )
                raise _NullBubble
            return completed
        if value is None:
            return None
        if isinstance(type_, ListType):
            if isinstance(value, (str, bytes, Mapping)) or not _is_iterable(value):
                self.errors.append(
                    GraphQLError(
                        f"Expected a list for field {info.field_name!r}, "
                        f"got {type(value).__name__}.",
                        path=path,
                    )
                )
                return None
            items: list[Any] = []
            for index, item in enumerate(value):
                try:
                    items.append(
                        await self._complete_value(
                            type_.of_type, item, selection_set, [*path, index], info
                        )
                    )
                except _NullBubble:
                    if isinstance(type_.of_type, NonNullType):
                        raise
                    items.append(None)
            return items
        if isinstance(type_, (ScalarType, EnumType)):
            try:
                return type_.serialize(value)
            except ValueError as exc:
                self.errors.append(GraphQLError(str(exc), path=path))
                return None
        if isinstance(type_, ObjectType):
            return await self.execute_selection_set(type_, value, selection_set, path)
        self.errors.append(GraphQLError(f"Unsupported type {type_str(type_)}", path=path))
        return None


def _is_iterable(value: Any) -> bool:
    try:
        iter(value)
    except TypeError:
        return False
    return True


def _default_resolve(parent: Any, field_name: str, info: ResolveInfo, args: dict[str, Any]) -> Any:
    if parent is None:
        return None
    if isinstance(parent, Mapping):
        value = parent.get(field_name)
    else:
        value = getattr(parent, field_name, None)
    if callable(value):
        return call_resolver(value, parent, info, args)
    return value


# ---------------------------------------------------------------------------
# Introspection subset
# ---------------------------------------------------------------------------


def _type_repr(type_: Any) -> dict[str, Any]:
    return {"_type": type_}


def _kind_of(type_: Any) -> str:
    return str(type_.kind)


def _build_introspection_types(schema: Schema) -> dict[str, ObjectType]:
    types: dict[str, ObjectType] = {}

    types["__EnumValue"] = ObjectType(
        "__EnumValue",
        {
            "name": String,
            "description": String,
            "isDeprecated": Field(Boolean, resolver=lambda p, i: False),
            "deprecationReason": String,
        },
    )
    types["__InputValue"] = ObjectType(
        "__InputValue",
        {
            "name": String,
            "description": String,
            "type": Field(lambda: types["__Type"], resolver=lambda p, i: {"_type": p["_type"]}),
            "defaultValue": Field(
                String,
                resolver=lambda p, i: print_value(p["default"]) if p.get("has_default") else None,
            ),
        },
    )
    types["__Field"] = ObjectType(
        "__Field",
        {
            "name": String,
            "description": String,
            "args": Field(
                ListType(lambda: types["__InputValue"]),
                resolver=lambda p, i: p["args"],
            ),
            "type": Field(lambda: types["__Type"], resolver=lambda p, i: {"_type": p["_type"]}),
            "isDeprecated": Field(Boolean, resolver=lambda p, i: p.get("deprecation") is not None),
            "deprecationReason": Field(String, resolver=lambda p, i: p.get("deprecation")),
        },
    )
    types["__Directive"] = ObjectType(
        "__Directive",
        {
            "name": String,
            "description": String,
            "locations": Field(ListType(String), resolver=lambda p, i: p["locations"]),
            "args": Field(ListType(lambda: types["__InputValue"]), resolver=lambda p, i: p["args"]),
            "isRepeatable": Field(Boolean, resolver=lambda p, i: False),
        },
    )

    def resolve_fields(parent: Any, info: ResolveInfo, includeDeprecated: bool = False) -> Any:
        type_ = parent["_type"]
        if not isinstance(type_, ObjectType):
            return None
        out = []
        for name, fld in type_.fields.items():
            if fld.deprecation_reason and not includeDeprecated:
                continue
            out.append(
                {
                    "name": name,
                    "description": fld.description,
                    "_type": fld.resolved_type,
                    "deprecation": fld.deprecation_reason,
                    "args": [
                        {
                            "name": arg_name,
                            "description": arg.description,
                            "_type": arg.resolved_type,
                            "default": arg.default if arg.has_default else None,
                            "has_default": arg.has_default,
                        }
                        for arg_name, arg in fld.arguments.items()
                    ],
                }
            )
        return out

    def resolve_enum_values(parent: Any, info: ResolveInfo, includeDeprecated: bool = False) -> Any:
        type_ = parent["_type"]
        if not isinstance(type_, EnumType):
            return None
        return [{"name": name, "description": None} for name in type_.values]

    def resolve_input_fields(parent: Any, info: ResolveInfo) -> Any:
        type_ = parent["_type"]
        if not isinstance(type_, InputObjectType):
            return None
        return [
            {
                "name": name,
                "description": fld.description,
                "_type": fld.resolved_type,
                "default": fld.default if fld.has_default else None,
                "has_default": fld.has_default,
            }
            for name, fld in type_.fields.items()
        ]

    types["__Type"] = ObjectType(
        "__Type",
        {
            "kind": Field(String, resolver=lambda p, i: _kind_of(p["_type"])),
            "name": Field(
                String,
                resolver=lambda p, i: (
                    None if isinstance(p["_type"], (ListType, NonNullType)) else p["_type"].name
                ),
            ),
            "description": Field(
                String, resolver=lambda p, i: getattr(p["_type"], "description", None)
            ),
            "fields": Field(
                ListType(lambda: types["__Field"]),
                args={"includeDeprecated": Argument(Boolean, default=False)},
                resolver=resolve_fields,
            ),
            "interfaces": Field(ListType(lambda: types["__Type"]), resolver=lambda p, i: []),
            "possibleTypes": Field(ListType(lambda: types["__Type"]), resolver=lambda p, i: None),
            "enumValues": Field(
                ListType(lambda: types["__EnumValue"]),
                args={"includeDeprecated": Argument(Boolean, default=False)},
                resolver=resolve_enum_values,
            ),
            "inputFields": Field(
                ListType(lambda: types["__InputValue"]), resolver=resolve_input_fields
            ),
            "ofType": Field(
                lambda: types["__Type"],
                resolver=lambda p, i: (
                    {"_type": p["_type"].of_type}
                    if isinstance(p["_type"], (ListType, NonNullType))
                    else None
                ),
            ),
            "specifiedByURL": Field(String, resolver=lambda p, i: None),
        },
    )

    def directive_repr(name: str) -> dict[str, Any]:
        return {
            "name": name,
            "description": f"Directs the executor to {'skip' if name == 'skip' else 'include'} "
            "this field or fragment when the `if` argument is "
            f"{'true' if name == 'skip' else 'false'}.",
            "locations": ["FIELD", "FRAGMENT_SPREAD", "INLINE_FRAGMENT"],
            "args": [
                {
                    "name": "if",
                    "description": None,
                    "_type": NonNullType(Boolean),
                    "default": None,
                    "has_default": False,
                }
            ],
        }

    types["__Schema"] = ObjectType(
        "__Schema",
        {
            "description": Field(String, resolver=lambda p, i: p["_schema"].description),
            "types": Field(
                ListType(lambda: types["__Type"]),
                resolver=lambda p, i: [{"_type": t} for t in p["_schema"].type_map.values()],
            ),
            "queryType": Field(
                lambda: types["__Type"],
                resolver=lambda p, i: {"_type": p["_schema"].query_type},
            ),
            "mutationType": Field(
                lambda: types["__Type"],
                resolver=lambda p, i: (
                    {"_type": p["_schema"].mutation_type}
                    if p["_schema"].mutation_type is not None
                    else None
                ),
            ),
            "subscriptionType": Field(lambda: types["__Type"], resolver=lambda p, i: None),
            "directives": Field(
                ListType(lambda: types["__Directive"]),
                resolver=lambda p, i: [directive_repr("skip"), directive_repr("include")],
            ),
        },
    )
    _ = schema
    return types
