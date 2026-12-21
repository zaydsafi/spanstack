"""Lexer + recursive-descent parser for GraphQL executable documents.

Supports operations (query/mutation, named or anonymous shorthand),
variable definitions with defaults, aliases, arguments, directives,
named fragments and inline fragments, and all literal value kinds
(int, float, string, block string, boolean, null, enum, list, object).
Schema-definition language (``type Foo { ... }``) is intentionally not
parsed — schemas are defined in Python (see :mod:`spanstack_graphql.types`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from spanstack_graphql.types import GraphQLError

__all__ = [
    "DirectiveNode",
    "Document",
    "EnumValue",
    "FieldNode",
    "FragmentDefinition",
    "FragmentSpread",
    "InlineFragment",
    "OperationDefinition",
    "Variable",
    "VariableDefinition",
    "parse",
    "parse_type_ref",
]


@dataclass
class Variable:
    name: str


@dataclass
class EnumValue:
    name: str


@dataclass
class DirectiveNode:
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    line: int = 1
    column: int = 1


@dataclass
class FieldNode:
    name: str
    alias: str | None = None
    arguments: dict[str, Any] = field(default_factory=dict)
    directives: list[DirectiveNode] = field(default_factory=list)
    selection_set: list[Any] = field(default_factory=list)
    line: int = 1
    column: int = 1

    @property
    def response_key(self) -> str:
        return self.alias or self.name


@dataclass
class FragmentSpread:
    name: str
    directives: list[DirectiveNode] = field(default_factory=list)
    line: int = 1
    column: int = 1


@dataclass
class InlineFragment:
    type_condition: str | None = None
    directives: list[DirectiveNode] = field(default_factory=list)
    selection_set: list[Any] = field(default_factory=list)
    line: int = 1
    column: int = 1


@dataclass
class VariableDefinition:
    name: str
    type_name: str  # rendered type reference, e.g. "[String!]!"
    default: Any = None
    has_default: bool = False
    directives: list[DirectiveNode] = field(default_factory=list)


@dataclass
class OperationDefinition:
    operation: str  # "query" | "mutation" | "subscription"
    name: str | None
    variable_definitions: list[VariableDefinition]
    directives: list[DirectiveNode]
    selection_set: list[Any]
    line: int = 1
    column: int = 1


@dataclass
class FragmentDefinition:
    name: str
    type_condition: str
    directives: list[DirectiveNode]
    selection_set: list[Any]
    line: int = 1
    column: int = 1


@dataclass
class Document:
    operations: list[OperationDefinition]
    fragments: dict[str, FragmentDefinition]


_TOKEN_RE = re.compile(
    r"""
    (?P<ws>[\s,\ufeff]+)
  | (?P<comment>\#[^\n]*)
  | (?P<blockstring>\"\"\"(?:\\.|[^\\])*?\"\"\")
  | (?P<string>\"(?:\\.|[^\"\\\n])*\")
  | (?P<number>-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?)
  | (?P<name>[_A-Za-z]\w*)
  | (?P<spread>\.\.\.)
  | (?P<punct>[!$():=@\[\]{|}&])
    """,
    re.VERBOSE,
)

_ESCAPES = {
    '"': '"',
    "/": "/",
    "\\": "\\",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}


@dataclass
class _Token:
    kind: str
    value: str
    line: int
    column: int


def _lex(source: str) -> list[_Token]:
    tokens: list[_Token] = []
    pos, line, line_start = 0, 1, 0
    while pos < len(source):
        match = _TOKEN_RE.match(source, pos)
        if not match:
            raise GraphQLError(
                f"Syntax error: unexpected character {source[pos]!r}",
                locations=[{"line": line, "column": pos - line_start + 1}],
            )
        kind = match.lastgroup or ""
        text = match.group()
        column = pos - line_start + 1
        if kind not in ("ws", "comment"):
            tokens.append(_Token(kind, text, line, column))
        newlines = text.count("\n")
        if newlines:
            line += newlines
            line_start = pos + text.rindex("\n") + 1
        pos = match.end()
    tokens.append(_Token("eof", "", line, pos - line_start + 1))
    return tokens


def _unquote(token: _Token) -> str:
    if token.kind == "blockstring":
        body = token.value[3:-3].replace('\\"""', '"""')
        lines = body.split("\n")
        # Common-indent removal, per spec (simplified).
        indents = [len(ln) - len(ln.lstrip()) for ln in lines[1:] if ln.strip()]
        if indents:
            cut = min(indents)
            lines = [lines[0]] + [ln[cut:] if len(ln) >= cut else ln for ln in lines[1:]]
        while lines and not lines[0].strip():
            lines.pop(0)
        while lines and not lines[-1].strip():
            lines.pop()
        return "\n".join(lines)
    body = token.value[1:-1]
    out: list[str] = []
    i = 0
    while i < len(body):
        char = body[i]
        if char != "\\":
            out.append(char)
            i += 1
            continue
        esc = body[i + 1] if i + 1 < len(body) else ""
        if esc == "u":
            if i + 2 < len(body) and body[i + 2] == "{":
                end = body.index("}", i)
                out.append(chr(int(body[i + 3 : end], 16)))
                i = end + 1
            else:
                out.append(chr(int(body[i + 2 : i + 6], 16)))
                i += 6
        elif esc in _ESCAPES:
            out.append(_ESCAPES[esc])
            i += 2
        else:
            raise GraphQLError(
                f"Syntax error: invalid escape sequence \\{esc}",
                locations=[{"line": token.line, "column": token.column}],
            )
    return "".join(out)


class _Parser:
    def __init__(self, source: str) -> None:
        self.tokens = _lex(source)
        self.pos = 0

    @property
    def current(self) -> _Token:
        return self.tokens[self.pos]

    def advance(self) -> _Token:
        token = self.current
        self.pos += 1
        return token

    def error(self, message: str, token: _Token | None = None) -> GraphQLError:
        token = token or self.current
        return GraphQLError(
            f"Syntax error: {message}",
            locations=[{"line": token.line, "column": token.column}],
        )

    def expect_punct(self, value: str) -> _Token:
        token = self.current
        if token.kind != "punct" or token.value != value:
            raise self.error(f"expected {value!r}, found {token.value!r}")
        return self.advance()

    def skip_punct(self, value: str) -> bool:
        if self.current.kind == "punct" and self.current.value == value:
            self.advance()
            return True
        return False

    def expect_name(self, what: str = "name") -> _Token:
        token = self.current
        if token.kind != "name":
            raise self.error(f"expected {what}, found {token.value!r}")
        return self.advance()

    # -- document ------------------------------------------------------
    def parse_document(self) -> Document:
        operations: list[OperationDefinition] = []
        fragments: dict[str, FragmentDefinition] = {}
        while self.current.kind != "eof":
            token = self.current
            if token.kind == "punct" and token.value == "{":
                operations.append(
                    OperationDefinition(
                        "query",
                        None,
                        [],
                        [],
                        self.parse_selection_set(),
                        token.line,
                        token.column,
                    )
                )
            elif token.kind == "name" and token.value in ("query", "mutation", "subscription"):
                operations.append(self.parse_operation())
            elif token.kind == "name" and token.value == "fragment":
                fragment = self.parse_fragment()
                if fragment.name in fragments:
                    raise self.error(f"duplicate fragment {fragment.name!r}", token)
                fragments[fragment.name] = fragment
            elif token.kind in ("string", "blockstring"):
                raise self.error("descriptions / SDL definitions are not supported")
            else:
                raise self.error(f"unexpected {token.value!r}")
        if not operations:
            raise self.error("document contains no operation")
        return Document(operations, fragments)

    def parse_operation(self) -> OperationDefinition:
        keyword = self.advance()
        name = None
        if self.current.kind == "name":
            name = self.advance().value
        variables = self.parse_variable_definitions()
        directives = self.parse_directives()
        selection = self.parse_selection_set()
        return OperationDefinition(
            keyword.value,
            name,
            variables,
            directives,
            selection,
            keyword.line,
            keyword.column,
        )

    def parse_fragment(self) -> FragmentDefinition:
        keyword = self.advance()  # fragment
        name_token = self.expect_name("fragment name")
        if name_token.value == "on":
            raise self.error("fragment name must not be 'on'", name_token)
        on = self.expect_name("'on'")
        if on.value != "on":
            raise self.error("expected 'on' in fragment definition", on)
        type_condition = self.expect_name("type condition").value
        directives = self.parse_directives()
        selection = self.parse_selection_set()
        return FragmentDefinition(
            name_token.value,
            type_condition,
            directives,
            selection,
            keyword.line,
            keyword.column,
        )

    def parse_variable_definitions(self) -> list[VariableDefinition]:
        if not self.skip_punct("("):
            return []
        definitions: list[VariableDefinition] = []
        while not self.skip_punct(")"):
            self.expect_punct("$")
            name = self.expect_name("variable name").value
            self.expect_punct(":")
            type_name = self.parse_type_ref()
            has_default = self.skip_punct("=")
            default = self.parse_value(const=True) if has_default else None
            directives = self.parse_directives()
            definitions.append(
                VariableDefinition(name, type_name, default, has_default, directives)
            )
        return definitions

    def parse_type_ref(self) -> str:
        if self.skip_punct("["):
            inner = self.parse_type_ref()
            self.expect_punct("]")
            rendered = f"[{inner}]"
        else:
            rendered = self.expect_name("type name").value
        if self.skip_punct("!"):
            rendered += "!"
        return rendered

    def parse_directives(self) -> list[DirectiveNode]:
        directives: list[DirectiveNode] = []
        while self.skip_punct("@"):
            token = self.expect_name("directive name")
            arguments = self.parse_arguments() if self.current.value == "(" else {}
            directives.append(DirectiveNode(token.value, arguments, token.line, token.column))
        return directives

    def parse_arguments(self) -> dict[str, Any]:
        self.expect_punct("(")
        arguments: dict[str, Any] = {}
        while not self.skip_punct(")"):
            name = self.expect_name("argument name").value
            self.expect_punct(":")
            if name in arguments:
                raise self.error(f"duplicate argument {name!r}")
            arguments[name] = self.parse_value()
        return arguments

    def parse_selection_set(self) -> list[Any]:
        self.expect_punct("{")
        selections: list[Any] = []
        while not self.skip_punct("}"):
            if self.current.kind == "eof":
                raise self.error("unterminated selection set")
            selections.append(self.parse_selection())
        if not selections:
            raise self.error("selection set must not be empty")
        return selections

    def parse_selection(self) -> Any:
        token = self.current
        if token.kind == "spread":
            self.advance()
            if self.current.kind == "name" and self.current.value == "on":
                self.advance()
                type_condition = self.expect_name("type condition").value
                directives = self.parse_directives()
                selection = self.parse_selection_set()
                return InlineFragment(
                    type_condition, directives, selection, token.line, token.column
                )
            if self.current.kind == "name":
                name = self.advance().value
                directives = self.parse_directives()
                return FragmentSpread(name, directives, token.line, token.column)
            directives = self.parse_directives()
            selection = self.parse_selection_set()
            return InlineFragment(None, directives, selection, token.line, token.column)
        name_token = self.expect_name("field name")
        alias = None
        name = name_token.value
        if self.skip_punct(":"):
            alias = name
            name = self.expect_name("field name").value
        arguments = self.parse_arguments() if self.current.value == "(" else {}
        directives = self.parse_directives()
        field_selection: list[Any] = []
        if self.current.kind == "punct" and self.current.value == "{":
            field_selection = self.parse_selection_set()
        return FieldNode(
            name,
            alias,
            arguments,
            directives,
            field_selection,
            name_token.line,
            name_token.column,
        )

    def parse_value(self, *, const: bool = False) -> Any:
        token = self.current
        if token.kind == "punct" and token.value == "$":
            if const:
                raise self.error("variable not allowed in constant value")
            self.advance()
            return Variable(self.expect_name("variable name").value)
        if token.kind == "punct" and token.value == "[":
            self.advance()
            items = []
            while not self.skip_punct("]"):
                items.append(self.parse_value(const=const))
            return items
        if token.kind == "punct" and token.value == "{":
            self.advance()
            obj: dict[str, Any] = {}
            while not self.skip_punct("}"):
                key = self.expect_name("object field name").value
                self.expect_punct(":")
                obj[key] = self.parse_value(const=const)
            return obj
        if token.kind == "number":
            self.advance()
            if any(c in token.value for c in ".eE"):
                return float(token.value)
            return int(token.value)
        if token.kind in ("string", "blockstring"):
            self.advance()
            return _unquote(token)
        if token.kind == "name":
            self.advance()
            if token.value == "true":
                return True
            if token.value == "false":
                return False
            if token.value == "null":
                return None
            return EnumValue(token.value)
        raise self.error(f"unexpected {token.value!r} in value position")


def parse(source: str) -> Document:
    """Parse a GraphQL executable document or raise :class:`GraphQLError`."""
    if not isinstance(source, str) or not source.strip():
        raise GraphQLError("Syntax error: query must be a non-empty string")
    return _Parser(source).parse_document()


def parse_type_ref(rendered: str) -> Any:
    """Parse a rendered type reference like ``[String!]!`` into a nested
    ``(kind, inner_or_name)`` tuple for resolution against a schema."""
    parser = _Parser(rendered)
    result = _type_ref_ast(parser)
    if parser.current.kind != "eof":
        raise parser.error("trailing characters in type reference")
    return result


def _type_ref_ast(parser: _Parser) -> Any:
    if parser.skip_punct("["):
        inner = _type_ref_ast(parser)
        parser.expect_punct("]")
        node: Any = ("LIST", inner)
    else:
        node = ("NAMED", parser.expect_name("type name").value)
    if parser.skip_punct("!"):
        node = ("NON_NULL", node)
    return node
