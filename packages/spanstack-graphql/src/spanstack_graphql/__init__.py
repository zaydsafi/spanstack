"""Spanstack GraphQL: schema definition, execution and HTTP mounting.

Stdlib-only. See README.md for a tour; limits (no subscriptions,
interfaces/unions or SDL) are documented in ``execution.py``.
"""

from spanstack_graphql.execution import (
    ExecutionResult,
    ResolveInfo,
    Schema,
    execute,
    execute_sync,
)
from spanstack_graphql.http import GraphQLHTTPResponse, mount_graphql, playground_html
from spanstack_graphql.parser import parse
from spanstack_graphql.types import (
    ID,
    Argument,
    Boolean,
    EnumType,
    Field,
    Float,
    GraphQLError,
    InputField,
    InputObjectType,
    Int,
    List,
    ListType,
    NonNull,
    NonNullType,
    ObjectType,
    ScalarType,
    String,
)

__version__ = "0.21.0-alpha"

__all__ = [
    "ID",
    "Argument",
    "Boolean",
    "EnumType",
    "ExecutionResult",
    "Field",
    "Float",
    "GraphQLError",
    "GraphQLHTTPResponse",
    "InputField",
    "InputObjectType",
    "Int",
    "List",
    "ListType",
    "NonNull",
    "NonNullType",
    "ObjectType",
    "ResolveInfo",
    "ScalarType",
    "Schema",
    "String",
    "__version__",
    "execute",
    "execute_sync",
    "mount_graphql",
    "parse",
    "playground_html",
]
