"""Abstract syntax tree nodes for the Spanstack language.

This module is the contract between the front end (lexer/parser) and the
later phases (semantic analysis, type checking, interpreter, code
generation).  Every node is a dataclass whose positional fields are listed
in the class definition; ``span`` is always a keyword-only field with a
default, so nodes can be constructed positionally without a span::

    Binary("+", Literal(1, "int"), Literal(2, "int"))
    Name("users", span=some_span)

``span`` is excluded from equality and ``repr`` so that hand-built trees
compare equal to parsed trees that differ only in source positions.

Notes on specific nodes:

* ``Program.body`` mixes declarations and top-level statements in source
  order; ``Program.imports`` holds every top-level import.
* ``Import.names is None`` means a whole-module import
  (``import a.b [as x]``); otherwise it is a list of ``(name, alias)``
  pairs from a ``from ... import ...`` statement.  ``python=True`` marks
  ``import python:math`` style imports of Python modules.
* ``FunctionDecl.body is None`` is a signature without a body (interface
  methods, abstract trait methods).  ``decorators`` is a list of
  expression nodes (``Name``/``Member``/``Call``), empty when absent.
* ``ClassDecl.kind`` is ``"class"``, ``"struct"`` or ``"trait"``;
  ``bases`` holds ``extends`` names, ``interfaces`` holds ``implements``
  names (both dotted strings).
* ``Assign`` is an expression node; as a statement it appears directly in
  ``Block.statements`` (never wrapped in ``ExprStmt``).
* ``Binary.op`` is one of ``+ - * / // % ** == != < <= > >= && || in is
  .. ??`` -- the parser normalizes ``and``/``or`` to ``&&``/``||`` and
  ``not`` to unary ``!``.  ``Unary.op`` is ``-`` or ``!``.
* ``new Foo(args)`` parses to ``Call(Name("Foo"), args, kwargs)``;
  ``this``/``super`` parse to ``Name("this")``/``Name("super")``.
* ``InterpolatedString.parts`` mixes plain ``str`` literal chunks with
  expression nodes.
* Pattern nodes (``LiteralPattern``, ``NamePattern``, ``ListPattern``,
  ``OrPattern``) only appear inside ``MatchArm.pattern``.
  ``NamePattern("_")`` is the wildcard.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field, fields, is_dataclass
from typing import Any

from spanstack_language.diagnostics import Span

__all__ = [
    "Assign",
    "Await",
    "Binary",
    "Block",
    "Break",
    "Call",
    "Catch",
    "ClassDecl",
    "Continue",
    "DictLit",
    "EnumDecl",
    "ExprStmt",
    "FieldDecl",
    "ForIn",
    "FunctionDecl",
    "If",
    "Import",
    "Index",
    "InterfaceDecl",
    "InterpolatedString",
    "Lambda",
    "ListLit",
    "ListPattern",
    "Literal",
    "LiteralPattern",
    "Match",
    "MatchArm",
    "Member",
    "Name",
    "NamePattern",
    "Node",
    "OrPattern",
    "Param",
    "Program",
    "Return",
    "Ternary",
    "Throw",
    "Try",
    "TypeExpr",
    "Unary",
    "VarDecl",
    "Visitor",
    "While",
    "child_nodes",
    "node_to_dict",
    "walk",
]


@dataclass
class Node:
    """Base class for every AST node.

    ``span`` is keyword-only, defaults to ``None``, and is ignored by
    equality and ``repr``.
    """

    span: Span | None = field(default=None, kw_only=True, compare=False, repr=False)


# ---------------------------------------------------------------------------
# Program structure
# ---------------------------------------------------------------------------


@dataclass
class Program(Node):
    module: str | None = None
    imports: list[Import] = field(default_factory=list)
    body: list[Node] = field(default_factory=list)


@dataclass
class Import(Node):
    path: str
    alias: str | None = None
    python: bool = False
    # None = whole-module import; otherwise [(name, alias-or-None), ...]
    names: list[tuple[str, str | None]] | None = None


@dataclass
class Param(Node):
    name: str
    type: TypeExpr | None = None
    default: Node | None = None
    variadic: bool = False


@dataclass
class TypeExpr(Node):
    name: str  # possibly dotted, e.g. "spanstack.http.Response"
    args: list[TypeExpr] = field(default_factory=list)
    optional: bool = False


@dataclass
class FunctionDecl(Node):
    name: str
    params: list[Param] = field(default_factory=list)
    return_type: TypeExpr | None = None
    body: Block | None = None
    is_async: bool = False
    decorators: list[Node] = field(default_factory=list)
    visibility: str = "public"  # "public" | "private"
    is_static: bool = False


@dataclass
class FieldDecl(Node):
    name: str
    type: TypeExpr | None = None
    default: Node | None = None
    visibility: str = "public"  # "public" | "private"
    is_static: bool = False


@dataclass
class ClassDecl(Node):
    name: str
    bases: list[str] = field(default_factory=list)
    interfaces: list[str] = field(default_factory=list)
    members: list[Node] = field(default_factory=list)  # FunctionDecl | FieldDecl
    kind: str = "class"  # "class" | "struct" | "trait"
    decorators: list[Node] = field(default_factory=list)


@dataclass
class InterfaceDecl(Node):
    name: str
    methods: list[FunctionDecl] = field(default_factory=list)
    extends: list[str] = field(default_factory=list)
    # Decorators may precede an interface declaration in source; they are
    # preserved here (defaulted, so positional construction is unchanged).
    decorators: list[Node] = field(default_factory=list)


@dataclass
class EnumDecl(Node):
    name: str
    variants: list[tuple[str, Node | None]] = field(default_factory=list)
    # As with InterfaceDecl: source decorators are preserved here.
    decorators: list[Node] = field(default_factory=list)


@dataclass
class VarDecl(Node):
    name: str
    type: TypeExpr | None = None
    initializer: Node | None = None
    kind: str = "let"  # "let" | "var" | "const"


# ---------------------------------------------------------------------------
# Statements
# ---------------------------------------------------------------------------


@dataclass
class Block(Node):
    statements: list[Node] = field(default_factory=list)


@dataclass
class If(Node):
    cond: Node
    then_branch: Block
    else_branch: Block | If | None = None


@dataclass
class While(Node):
    cond: Node
    body: Block


@dataclass
class ForIn(Node):
    var: str
    iterable: Node
    body: Block


@dataclass
class Return(Node):
    value: Node | None = None


@dataclass
class Break(Node):
    pass


@dataclass
class Continue(Node):
    pass


@dataclass
class Throw(Node):
    expr: Node


@dataclass
class Catch(Node):
    name: str | None = None
    type_name: str | None = None
    body: Block = field(default_factory=Block)


@dataclass
class Try(Node):
    body: Block
    catches: list[Catch] = field(default_factory=list)
    finally_body: Block | None = None


@dataclass
class ExprStmt(Node):
    expr: Node


# ---------------------------------------------------------------------------
# Expressions
# ---------------------------------------------------------------------------


@dataclass
class Assign(Node):
    target: Node
    value: Node
    op: str = "="  # "=" | "+=" | "-=" | "*=" | "/=" | "%="


@dataclass
class Literal(Node):
    value: Any
    kind: str  # "int" | "float" | "string" | "bool" | "null"


@dataclass
class ListLit(Node):
    elements: list[Node] = field(default_factory=list)


@dataclass
class DictLit(Node):
    pairs: list[tuple[Node, Node]] = field(default_factory=list)


@dataclass
class Name(Node):
    id: str


@dataclass
class Binary(Node):
    op: str
    left: Node
    right: Node


@dataclass
class Unary(Node):
    op: str  # "-" | "!"
    operand: Node


@dataclass
class Ternary(Node):
    cond: Node
    then_expr: Node
    else_expr: Node


@dataclass
class Call(Node):
    func: Node
    args: list[Node] = field(default_factory=list)
    kwargs: list[tuple[str, Node]] = field(default_factory=list)


@dataclass
class Member(Node):
    obj: Node
    name: str
    optional: bool = False  # True for `obj?.name`


@dataclass
class Index(Node):
    obj: Node
    index: Node


@dataclass
class Lambda(Node):
    params: list[Param] = field(default_factory=list)
    body: Node = field(default_factory=Block)  # expression or Block
    is_async: bool = False


@dataclass
class Await(Node):
    expr: Node


@dataclass
class MatchArm(Node):
    pattern: Node
    guard: Node | None = None
    body: Node = field(default_factory=Block)  # expression or Block


@dataclass
class Match(Node):
    subject: Node
    arms: list[MatchArm] = field(default_factory=list)


@dataclass
class InterpolatedString(Node):
    parts: list[Any] = field(default_factory=list)  # str | expression Node


# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------


@dataclass
class LiteralPattern(Node):
    value: Any
    kind: str  # "int" | "float" | "string" | "bool" | "null"


@dataclass
class NamePattern(Node):
    name: str  # "_" is the wildcard


@dataclass
class ListPattern(Node):
    elements: list[Node] = field(default_factory=list)


@dataclass
class OrPattern(Node):
    alternatives: list[Node] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Traversal / serialization helpers
# ---------------------------------------------------------------------------


def child_nodes(node: Node) -> Iterator[Node]:
    """Yield the direct child nodes of ``node`` in field order."""
    for f in fields(node):
        if f.name == "span":
            continue
        yield from _nodes_in(getattr(node, f.name))


def _nodes_in(value: Any) -> Iterator[Node]:
    if isinstance(value, Node):
        yield value
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _nodes_in(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _nodes_in(item)


def walk(node: Node) -> Iterator[Node]:
    """Yield ``node`` and every descendant, depth-first pre-order."""
    yield node
    for child in child_nodes(node):
        yield from walk(child)


class Visitor:
    """Base class for AST visitors.

    Subclasses define ``visit_<ClassName>(self, node)`` methods; anything
    without a specific method falls back to :meth:`generic_visit`, which
    visits all children.  ``visit`` returns whatever the handler returns.
    """

    def visit(self, node: Node) -> Any:
        handler = getattr(self, f"visit_{type(node).__name__}", None)
        if handler is not None:
            return handler(node)
        return self.generic_visit(node)

    def generic_visit(self, node: Node) -> None:
        for child in child_nodes(node):
            self.visit(child)
        return None


def node_to_dict(node: Node) -> dict[str, Any]:
    """Return a JSON-serializable dict dump of an AST subtree.

    Each node becomes ``{"type": <class name>, <field>: <value>, ...,
    "span": {...} | None}``.  Tuples (enum variants, dict pairs, kwargs,
    import names) become lists.
    """
    result: dict[str, Any] = {"type": type(node).__name__}
    for f in fields(node):
        if f.name == "span":
            continue
        result[f.name] = _value_to_json(getattr(node, f.name))
    result["span"] = node.span.to_dict() if node.span is not None else None
    return result


def _value_to_json(value: Any) -> Any:
    if isinstance(value, Node):
        return node_to_dict(value)
    if is_dataclass(value) and not isinstance(value, type):
        # e.g. a Span stored somewhere other than Node.span
        return {f.name: _value_to_json(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, (list, tuple)):
        return [_value_to_json(item) for item in value]
    if isinstance(value, dict):
        return {str(k): _value_to_json(v) for k, v in value.items()}
    return value
