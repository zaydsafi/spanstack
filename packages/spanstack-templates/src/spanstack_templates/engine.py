"""A small, safe, Jinja-like template engine (original implementation).

Syntax: ``{{ expr }}``, ``{% if/elif/else/endif %}``,
``{% for x in xs %}...{% else %}...{% endfor %}`` (with
``loop.index/index0/first/last/length``), ``{% include "name" %}``
(optionally ``{% include "name" with a=expr, b=2 %}``),
``{% component "alert" type="success" %}inner{% endcomponent %}``
(the inner body is available to the component template as the
``slot`` variable), ``{% extends "base" %}`` with
``{% block name %}`` and ``{{ super() }}``, ``{# comments #}``,
``{% set x = expr %}`` and whitespace control via ``{{- -}}`` /
``{%- -%}``.

Safety/semantics decisions (documented behaviour):

* Autoescaping is on by default; ``|safe`` / :class:`Markup` bypass it.
* Undefined variables render as empty strings and are falsy in
  conditions; attribute/index access on them is also undefined.
* Attribute access never reaches private/dunder names (``x.__class__``
  is undefined) and never returns callables, so templates cannot call
  methods.  The only callables are ``super()`` inside a block and
  plain helper names allowlisted via ``callable_names`` on the
  :class:`Environment` (or :class:`Template`), e.g.
  ``Environment(callable_names={"url"})`` enables
  ``{{ url('posts.show', id=post.id) }}``.  The helper itself is
  looked up in the render context at render time; a missing or
  non-callable value raises :class:`TemplateRenderError`, and the
  result is autoescaped unless it is :class:`Markup`.
* ``None`` renders as an empty string.
"""

from __future__ import annotations

import ast
import re
from collections import OrderedDict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from spanstack_templates.filters import FILTERS, UNDEFINED, Markup, escape

__all__ = [
    "Environment",
    "Markup",
    "Template",
    "TemplateError",
    "TemplateNotFound",
    "TemplateRenderError",
    "TemplateSyntaxError",
    "escape",
]

_MAX_DEPTH = 50


class TemplateError(Exception):
    """Base class for template errors."""


class TemplateSyntaxError(TemplateError):
    def __init__(
        self, message: str, line: int | None = None, template_name: str | None = None
    ) -> None:
        self.message = message
        self.line = line
        self.template_name = template_name
        where = f" in {template_name!r}" if template_name else ""
        at = f" at line {line}" if line is not None else ""
        super().__init__(f"Template syntax error{where}{at}: {message}")


class TemplateNotFound(TemplateError):
    def __init__(self, name: str) -> None:
        self.name = name
        super().__init__(f"Template not found: {name!r}")


class TemplateRenderError(TemplateError):
    def __init__(
        self, message: str, line: int | None = None, template_name: str | None = None
    ) -> None:
        self.message = message
        self.line = line
        self.template_name = template_name
        where = f" in {template_name!r}" if template_name else ""
        at = f" at line {line}" if line is not None else ""
        super().__init__(f"Template render error{where}{at}: {message}")


# --------------------------------------------------------------------------
# Lexer
# --------------------------------------------------------------------------

_OPEN_RE = re.compile(r"\{\{-?|\{%-?|\{#-?")
_CLOSE_RES = {
    "{{": re.compile(r"-?\}\}"),
    "{%": re.compile(r"-?%\}"),
    "{#": re.compile(r"-?#\}"),
}
_KINDS = {"{{": "var", "{%": "block", "{#": "comment"}


@dataclass
class _Token:
    kind: str  # "text" | "var" | "block"
    content: str
    line: int


def _line_at(source: str, pos: int) -> int:
    return source.count("\n", 0, pos) + 1


def _lex(source: str, template_name: str | None) -> list[_Token]:
    tokens: list[_Token] = []
    pos = 0
    trim_next_left = False
    while True:
        match = _OPEN_RE.search(source, pos)
        if match is None:
            break
        opening = match.group(0)
        base = opening[:2]
        text = source[pos : match.start()]
        if trim_next_left:
            text = text.lstrip()
            trim_next_left = False
        if opening.endswith("-"):
            text = text.rstrip()
        if text:
            tokens.append(_Token("text", text, _line_at(source, pos)))
        close = _CLOSE_RES[base].search(source, match.end())
        if close is None:
            raise TemplateSyntaxError(
                f"unclosed tag {base!r}", _line_at(source, match.start()), template_name
            )
        if close.group(0).startswith("-"):
            trim_next_left = True
        kind = _KINDS[base]
        if kind != "comment":
            content = source[match.end() : close.start()].strip()
            tokens.append(_Token(kind, content, _line_at(source, match.start())))
        pos = close.end()
    tail = source[pos:]
    if trim_next_left:
        tail = tail.lstrip()
    if tail:
        tokens.append(_Token("text", tail, _line_at(source, pos)))
    return tokens


# --------------------------------------------------------------------------
# Expression parser
# --------------------------------------------------------------------------

_EXPR_TOKEN_RE = re.compile(
    r"""
    \s*(?:
        (?P<number>\d+\.\d+|\d+)
      | (?P<string>'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*")
      | (?P<name>[A-Za-z_][A-Za-z0-9_]*)
      | (?P<op>==|!=|<=|>=|//|\*\*|[<>\+\-\*/%\(\),\[\]\.\|=])
    )
    """,
    re.VERBOSE,
)

_KEYWORDS = {
    "true": True,
    "True": True,
    "false": False,
    "False": False,
    "none": None,
    "None": None,
    "null": None,
}

# Names that can never be a plain variable/helper/prop name in an
# expression (``super`` is allowed in ``callable_names`` but is always
# the block ``super()``, never a context lookup).
_RESERVED_NAMES = frozenset({"and", "or", "not", "in", "if", "else", *_KEYWORDS})

_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _validate_callable_names(
    callable_names: Iterable[str] | str | None,
) -> frozenset[str]:
    """Normalise/validate a ``callable_names`` allowlist.

    ``None`` means "no helpers" here (``Template`` treats ``None`` as
    "inherit from the environment" before calling this).  A bare
    string is a single helper name, not an iterable of characters.
    """
    if callable_names is None:
        return frozenset()
    names = [callable_names] if isinstance(callable_names, str) else list(callable_names)
    for name in names:
        if not isinstance(name, str) or _NAME_RE.match(name) is None:
            raise ValueError(f"invalid callable name {name!r}: must be a valid identifier")
        if name in _RESERVED_NAMES:
            raise ValueError(f"invalid callable name {name!r}: reserved word")
    return frozenset(names)


@dataclass
class _ExprToken:
    kind: str
    value: Any


def _lex_expr(source: str, line: int, template_name: str | None) -> list[_ExprToken]:
    tokens: list[_ExprToken] = []
    pos = 0
    while pos < len(source):
        if source[pos:].strip() == "":
            break
        match = _EXPR_TOKEN_RE.match(source, pos)
        if match is None:
            raise TemplateSyntaxError(
                f"unexpected character {source[pos]!r} in expression", line, template_name
            )
        pos = match.end()
        if match.group("number") is not None:
            raw = match.group("number")
            tokens.append(_ExprToken("number", float(raw) if "." in raw else int(raw)))
        elif match.group("string") is not None:
            try:
                value = ast.literal_eval(match.group("string"))
            except (ValueError, SyntaxError):
                raise TemplateSyntaxError("invalid string literal", line, template_name) from None
            tokens.append(_ExprToken("string", value))
        elif match.group("name") is not None:
            tokens.append(_ExprToken("name", match.group("name")))
        else:
            tokens.append(_ExprToken("op", match.group("op")))
    tokens.append(_ExprToken("eof", None))
    return tokens


# Expression AST nodes are tuples, e.g. ("bin", "+", left, right).
Expr = tuple


class _ExprParser:
    def __init__(
        self,
        source: str,
        line: int,
        template_name: str | None,
        filter_names: set[str],
        callable_names: frozenset[str] = frozenset(),
    ) -> None:
        self.tokens = _lex_expr(source, line, template_name)
        self.pos = 0
        self.line = line
        self.template_name = template_name
        self.filter_names = filter_names
        self.callable_names = callable_names

    def _error(self, message: str) -> TemplateSyntaxError:
        return TemplateSyntaxError(message, self.line, self.template_name)

    def _peek(self) -> _ExprToken:
        return self.tokens[self.pos]

    def _next(self) -> _ExprToken:
        token = self.tokens[self.pos]
        self.pos += 1
        return token

    def _accept_op(self, op: str) -> bool:
        token = self._peek()
        if token.kind == "op" and token.value == op:
            self.pos += 1
            return True
        return False

    def _expect_op(self, op: str) -> None:
        if not self._accept_op(op):
            raise self._error(f"expected {op!r} in expression")

    def _accept_name(self, name: str) -> bool:
        token = self._peek()
        if token.kind == "name" and token.value == name:
            self.pos += 1
            return True
        return False

    def parse(self) -> Expr:
        node = self.parse_expression()
        self.expect_eof()
        return node

    def parse_expression(self) -> Expr:
        """Parse one expression, leaving any trailing tokens unconsumed.

        Used by ``include``/``component``, whose template-name
        expression is followed by ``with ...`` / prop assignments.
        Expression parsing naturally stops before a bare name such as
        ``with`` or a prop name, since neither is an operator.
        """
        if self._peek().kind == "eof":
            raise self._error("empty expression")
        return self._parse_ternary()

    def expect_eof(self) -> None:
        if self._peek().kind != "eof":
            raise self._error(f"unexpected token {self._peek().value!r} in expression")

    def parse_assignments(self, *, required: bool, what: str) -> list[tuple[str, Expr]]:
        """Parse ``name=expr`` pairs separated by commas and/or spaces.

        Values are full expressions; commas inside lists/calls/filter
        arguments are consumed by those constructs, so a top-level
        comma is always a separator.  A trailing comma is allowed.
        """
        assignments: list[tuple[str, Expr]] = []
        seen: set[str] = set()
        while self._peek().kind != "eof":
            token = self._next()
            if token.kind != "name" or token.value in _RESERVED_NAMES:
                raise self._error(f"expected {what} as name=expression, got {token.value!r}")
            if token.value in seen:
                raise self._error(f"duplicate {what} {token.value!r}")
            seen.add(token.value)
            # '==' lexes as a single token, so name==expr fails here.
            self._expect_op("=")
            assignments.append((token.value, self._parse_ternary()))
            self._accept_op(",")
        if required and not assignments:
            raise self._error(f"expected at least one {what} as name=expression")
        return assignments

    def _parse_call_args(self) -> tuple[list[Expr], list[tuple[str, Expr]]]:
        """Parse call arguments after ``(``: positional and ``name=expr``."""
        args: list[Expr] = []
        kwargs: list[tuple[str, Expr]] = []
        seen: set[str] = set()
        if self._accept_op(")"):
            return args, kwargs
        while True:
            token = self._peek()
            following = self.tokens[self.pos + 1]
            if token.kind == "name" and following.kind == "op" and following.value == "=":
                # Keyword argument.  '==' is a distinct token, so
                # f(a == 1) stays a positional comparison.
                if token.value in _RESERVED_NAMES:
                    raise self._error(f"invalid keyword argument name {token.value!r}")
                if token.value in seen:
                    raise self._error(f"duplicate keyword argument {token.value!r}")
                seen.add(token.value)
                self.pos += 2
                kwargs.append((token.value, self._parse_ternary()))
            else:
                if kwargs:
                    raise self._error("positional argument after keyword argument")
                args.append(self._parse_ternary())
            if self._accept_op(")"):
                return args, kwargs
            self._expect_op(",")
            if self._accept_op(")"):  # trailing comma
                return args, kwargs

    def _parse_ternary(self) -> Expr:
        value = self._parse_or()
        if self._accept_name("if"):
            condition = self._parse_or()
            if not self._accept_name("else"):
                raise self._error("expected 'else' in conditional expression")
            otherwise = self._parse_ternary()
            return ("ternary", value, condition, otherwise)
        return value

    def _parse_or(self) -> Expr:
        node = self._parse_and()
        while self._accept_name("or"):
            node = ("or", node, self._parse_and())
        return node

    def _parse_and(self) -> Expr:
        node = self._parse_not()
        while self._accept_name("and"):
            node = ("and", node, self._parse_not())
        return node

    def _parse_not(self) -> Expr:
        if self._accept_name("not"):
            # "x not in y" is handled in _parse_comparison, not here.
            return ("not", self._parse_not())
        return self._parse_comparison()

    def _parse_comparison(self) -> Expr:
        node = self._parse_additive()
        while True:
            token = self._peek()
            if token.kind == "op" and token.value in ("==", "!=", "<", "<=", ">", ">="):
                self.pos += 1
                node = ("bin", token.value, node, self._parse_additive())
            elif token.kind == "name" and token.value == "in":
                self.pos += 1
                node = ("bin", "in", node, self._parse_additive())
            elif (
                token.kind == "name"
                and token.value == "not"
                and self.tokens[self.pos + 1].kind == "name"
                and self.tokens[self.pos + 1].value == "in"
            ):
                self.pos += 2
                node = ("bin", "not in", node, self._parse_additive())
            else:
                return node

    def _parse_additive(self) -> Expr:
        node = self._parse_multiplicative()
        while True:
            if self._accept_op("+"):
                node = ("bin", "+", node, self._parse_multiplicative())
            elif self._accept_op("-"):
                node = ("bin", "-", node, self._parse_multiplicative())
            else:
                return node

    def _parse_multiplicative(self) -> Expr:
        node = self._parse_unary()
        while True:
            token = self._peek()
            if token.kind == "op" and token.value in ("*", "/", "//", "%", "**"):
                self.pos += 1
                node = ("bin", token.value, node, self._parse_unary())
            else:
                return node

    def _parse_unary(self) -> Expr:
        if self._accept_op("-"):
            return ("neg", self._parse_unary())
        if self._accept_op("+"):
            return self._parse_unary()
        return self._parse_postfix()

    def _parse_postfix(self) -> Expr:
        node = self._parse_primary()
        while True:
            if self._accept_op("."):
                token = self._next()
                if token.kind == "name":
                    node = ("attr", node, token.value)
                elif token.kind == "number" and isinstance(token.value, int):
                    node = ("attr", node, str(token.value))
                else:
                    raise self._error("expected attribute name after '.'")
            elif self._accept_op("["):
                index = self._parse_ternary()
                self._expect_op("]")
                node = ("index", node, index)
            elif self._accept_op("|"):
                token = self._next()
                if token.kind != "name":
                    raise self._error("expected filter name after '|'")
                if token.value not in self.filter_names:
                    raise self._error(f"unknown filter {token.value!r}")
                args: list[Expr] = []
                if self._accept_op("(") and not self._accept_op(")"):
                    while True:
                        args.append(self._parse_ternary())
                        if self._accept_op(")"):
                            break
                        self._expect_op(",")
                node = ("filter", node, token.value, args)
            elif self._peek().kind == "op" and self._peek().value == "(":
                if node == ("name", "super"):
                    self.pos += 1
                    self._expect_op(")")
                    node = ("super",)
                elif node[0] == "name" and node[1] in self.callable_names:
                    self.pos += 1
                    args, kwargs = self._parse_call_args()
                    node = ("call", node[1], args, kwargs)
                elif node[0] == "name":
                    raise self._error(
                        f"calling {node[1]!r} is not allowed "
                        "(only super() and names in callable_names may be called)"
                    )
                else:
                    raise self._error(
                        "calling values is not allowed "
                        "(attribute/method calls are forbidden; only super() "
                        "and names in callable_names may be called)"
                    )
            else:
                return node

    def _parse_primary(self) -> Expr:
        token = self._next()
        if token.kind in ("number", "string"):
            return ("lit", token.value)
        if token.kind == "name":
            if token.value in _KEYWORDS:
                return ("lit", _KEYWORDS[token.value])
            if token.value in ("and", "or", "not", "in", "if", "else"):
                raise self._error(f"unexpected keyword {token.value!r}")
            return ("name", token.value)
        if token.kind == "op" and token.value == "(":
            node = self._parse_ternary()
            self._expect_op(")")
            return node
        if token.kind == "op" and token.value == "[":
            items: list[Expr] = []
            if not self._accept_op("]"):
                while True:
                    items.append(self._parse_ternary())
                    if self._accept_op("]"):
                        break
                    self._expect_op(",")
            return ("list", items)
        raise self._error(f"unexpected token {token.value!r} in expression")


def _parse_expr(
    source: str,
    line: int,
    template_name: str | None,
    filter_names: set[str],
    callable_names: frozenset[str] = frozenset(),
) -> Expr:
    return _ExprParser(source, line, template_name, filter_names, callable_names).parse()


# --------------------------------------------------------------------------
# Template nodes and parser
# --------------------------------------------------------------------------


@dataclass
class _Text:
    text: str
    line: int


@dataclass
class _Output:
    expr: Expr
    line: int


@dataclass
class _If:
    branches: list[tuple[Expr, list[Any]]]
    else_body: list[Any]
    line: int


@dataclass
class _For:
    targets: list[str]
    expr: Expr
    body: list[Any]
    else_body: list[Any]
    line: int


@dataclass
class _Include:
    expr: Expr
    line: int
    with_kwargs: list[tuple[str, Expr]] = field(default_factory=list)


@dataclass
class _Component:
    expr: Expr
    props: list[tuple[str, Expr]]
    body: list[Any]
    line: int


@dataclass
class _Extends:
    expr: Expr
    line: int


@dataclass
class _Block:
    name: str
    body: list[Any]
    line: int


@dataclass
class _Set:
    name: str
    expr: Expr
    line: int


_END_TAGS = {"elif", "else", "endif", "endfor", "endblock", "endcomponent"}
_FOR_RE = re.compile(r"^for\s+(.+?)\s+in\s+(.+)$", re.DOTALL)
_SET_RE = re.compile(r"^set\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+)$", re.DOTALL)


class _TemplateParser:
    def __init__(
        self,
        tokens: list[_Token],
        template_name: str | None,
        filter_names: set[str],
        callable_names: frozenset[str] = frozenset(),
    ) -> None:
        self.tokens = tokens
        self.pos = 0
        self.template_name = template_name
        self.filter_names = filter_names
        self.callable_names = callable_names

    def _error(self, message: str, line: int) -> TemplateSyntaxError:
        return TemplateSyntaxError(message, line, self.template_name)

    def _expr_parser(self, source: str, line: int) -> _ExprParser:
        return _ExprParser(source, line, self.template_name, self.filter_names, self.callable_names)

    def _expr(self, source: str, line: int) -> Expr:
        return self._expr_parser(source, line).parse()

    @staticmethod
    def _tag(token: _Token) -> tuple[str, str]:
        parts = token.content.split(None, 1)
        if not parts:
            return "", ""
        return parts[0], (parts[1] if len(parts) > 1 else "")

    def parse(self) -> list[Any]:
        nodes, stop = self._parse_nodes(stop_tags=set(), top_level=True)
        if stop is not None:  # pragma: no cover - guarded in _parse_nodes
            raise self._error(f"unexpected tag {self._tag(stop)[0]!r}", stop.line)
        return nodes

    def _parse_nodes(
        self, stop_tags: set[str], top_level: bool = False
    ) -> tuple[list[Any], _Token | None]:
        nodes: list[Any] = []
        while self.pos < len(self.tokens):
            token = self.tokens[self.pos]
            if token.kind == "text":
                nodes.append(_Text(token.content, token.line))
                self.pos += 1
                continue
            if token.kind == "var":
                nodes.append(_Output(self._expr(token.content, token.line), token.line))
                self.pos += 1
                continue
            tag, rest = self._tag(token)
            if tag in stop_tags:
                return nodes, token
            if tag in _END_TAGS:
                raise self._error(f"unexpected tag {tag!r}", token.line)
            self.pos += 1
            if tag == "if":
                nodes.append(self._parse_if(rest, token))
            elif tag == "for":
                nodes.append(self._parse_for(token))
            elif tag == "block":
                nodes.append(self._parse_block(rest, token))
            elif tag == "include":
                nodes.append(self._parse_include(rest, token))
            elif tag == "component":
                nodes.append(self._parse_component(rest, token))
            elif tag == "extends":
                if not top_level:
                    raise self._error("extends must be at the top level", token.line)
                if not rest:
                    raise self._error("extends requires a template name", token.line)
                nodes.append(_Extends(self._expr(rest, token.line), token.line))
            elif tag == "set":
                match = _SET_RE.match(token.content)
                if match is None:
                    raise self._error("set syntax is: set name = expression", token.line)
                nodes.append(
                    _Set(match.group(1), self._expr(match.group(2), token.line), token.line)
                )
            elif tag == "":
                raise self._error("empty block tag", token.line)
            else:
                raise self._error(f"unknown tag {tag!r}", token.line)
        return nodes, None

    def _expect_end(self, stop: _Token | None, what: str, line: int) -> _Token:
        if stop is None:
            raise self._error(f"unclosed {what} block", line)
        self.pos += 1  # consume the end tag
        return stop

    def _parse_if(self, rest: str, token: _Token) -> _If:
        if not rest:
            raise self._error("if requires a condition", token.line)
        branches: list[tuple[Expr, list[Any]]] = []
        condition = self._expr(rest, token.line)
        while True:
            body, stop = self._parse_nodes(stop_tags={"elif", "else", "endif"})
            branches.append((condition, body))
            if stop is None:
                raise self._error("unclosed if block", token.line)
            tag, stop_rest = self._tag(stop)
            self.pos += 1
            if tag == "elif":
                if not stop_rest:
                    raise self._error("elif requires a condition", stop.line)
                condition = self._expr(stop_rest, stop.line)
                continue
            if tag == "else":
                else_body, stop = self._parse_nodes(stop_tags={"endif"})
                self._expect_end(stop, "if", token.line)
                return _If(branches, else_body, token.line)
            return _If(branches, [], token.line)

    def _parse_for(self, token: _Token) -> _For:
        match = _FOR_RE.match(token.content)
        if match is None:
            raise self._error("for syntax is: for item in items", token.line)
        targets = [part.strip() for part in match.group(1).split(",")]
        for target in targets:
            if _NAME_RE.match(target) is None:
                raise self._error(f"invalid loop variable {target!r}", token.line)
        expr = self._expr(match.group(2), token.line)
        body, stop = self._parse_nodes(stop_tags={"else", "endfor"})
        if stop is None:
            raise self._error("unclosed for block", token.line)
        tag, _ = self._tag(stop)
        self.pos += 1
        else_body: list[Any] = []
        if tag == "else":
            else_body, stop = self._parse_nodes(stop_tags={"endfor"})
            self._expect_end(stop, "for", token.line)
        return _For(targets, expr, body, else_body, token.line)

    def _parse_block(self, rest: str, token: _Token) -> _Block:
        name = rest.strip()
        if _NAME_RE.match(name) is None:
            raise self._error("block requires a valid name", token.line)
        body, stop = self._parse_nodes(stop_tags={"endblock"})
        end = self._expect_end(stop, "block", token.line)
        _, end_rest = self._tag(end)
        if end_rest.strip() and end_rest.strip() != name:
            raise self._error(
                f"endblock name {end_rest.strip()!r} does not match block {name!r}", end.line
            )
        return _Block(name, body, token.line)

    def _parse_include(self, rest: str, token: _Token) -> _Include:
        if not rest:
            raise self._error("include requires a template name", token.line)
        parser = self._expr_parser(rest, token.line)
        expr = parser.parse_expression()
        with_kwargs: list[tuple[str, Expr]] = []
        if parser._accept_name("with"):
            with_kwargs = parser.parse_assignments(required=True, what="include variable")
        parser.expect_eof()
        return _Include(expr, token.line, with_kwargs)

    def _parse_component(self, rest: str, token: _Token) -> _Component:
        if not rest:
            raise self._error("component requires a template name", token.line)
        parser = self._expr_parser(rest, token.line)
        expr = parser.parse_expression()
        # Props are written directly ({% component "alert" type="x" %});
        # an optional "with" before them is also accepted, mirroring
        # include.  (A prop literally named "with" is not supported.)
        parser._accept_name("with")
        props = parser.parse_assignments(required=False, what="component prop")
        parser.expect_eof()
        body, stop = self._parse_nodes(stop_tags={"endcomponent"})
        self._expect_end(stop, "component", token.line)
        return _Component(expr, props, body, token.line)


def _collect_blocks(nodes: list[Any], into: dict[str, _Block], template_name: str | None) -> None:
    for node in nodes:
        if isinstance(node, _Block):
            if node.name in into:
                raise TemplateSyntaxError(
                    f"duplicate block {node.name!r}", node.line, template_name
                )
            into[node.name] = node
            _collect_blocks(node.body, into, template_name)
        elif isinstance(node, _If):
            for _, body in node.branches:
                _collect_blocks(body, into, template_name)
            _collect_blocks(node.else_body, into, template_name)
        elif isinstance(node, _For):
            _collect_blocks(node.body, into, template_name)
            _collect_blocks(node.else_body, into, template_name)
        elif isinstance(node, _Component):
            _collect_blocks(node.body, into, template_name)


# --------------------------------------------------------------------------
# Evaluation and rendering
# --------------------------------------------------------------------------


@dataclass
class _RenderState:
    template: Template
    autoescape: bool
    depth: int
    blocks: dict[str, list[_Block]] = field(default_factory=dict)
    block_stack: list[tuple[str, int]] = field(default_factory=list)


def _get_attr(obj: Any, attr: str) -> Any:
    if obj is UNDEFINED or obj is None or attr.startswith("_"):
        return UNDEFINED
    if isinstance(obj, Mapping):
        return obj.get(attr, UNDEFINED)
    if isinstance(obj, (list, tuple, str)) and attr.isdigit():
        index = int(attr)
        return obj[index] if index < len(obj) else UNDEFINED
    value = getattr(obj, attr, UNDEFINED)
    if callable(value):
        return UNDEFINED
    return value


def _get_index(obj: Any, key: Any) -> Any:
    if obj is UNDEFINED or obj is None:
        return UNDEFINED
    try:
        return obj[key]
    except (KeyError, IndexError, TypeError):
        if isinstance(key, str):
            return _get_attr(obj, key)
        return UNDEFINED


def _eval(node: Expr, context: dict[str, Any], state: _RenderState, line: int) -> Any:
    kind = node[0]
    if kind == "lit":
        return node[1]
    if kind == "name":
        return context.get(node[1], UNDEFINED)
    if kind == "list":
        return [_eval(item, context, state, line) for item in node[1]]
    if kind == "attr":
        return _get_attr(_eval(node[1], context, state, line), node[2])
    if kind == "index":
        return _get_index(
            _eval(node[1], context, state, line), _eval(node[2], context, state, line)
        )
    if kind == "filter":
        value = _eval(node[1], context, state, line)
        args = [_eval(arg, context, state, line) for arg in node[3]]
        fn = state.template.filters[node[2]]
        try:
            return fn(value, *args)
        except TemplateError:
            raise
        except Exception as exc:
            raise TemplateRenderError(
                f"filter {node[2]!r} failed: {exc}", line, state.template.name
            ) from exc
    if kind == "super":
        fn = context.get("super")
        if fn is None or fn is UNDEFINED:
            return Markup("")
        return fn()
    if kind == "call":
        # Only allowlisted plain names reach here (enforced at parse
        # time); the callable itself comes from the render context.
        name = node[1]
        fn = context.get(name, UNDEFINED)
        if fn is UNDEFINED:
            raise TemplateRenderError(
                f"callable {name!r} is not available in the render context",
                line,
                state.template.name,
            )
        if not callable(fn):
            raise TemplateRenderError(
                f"callable {name!r} is not callable", line, state.template.name
            )
        args = [_eval(arg, context, state, line) for arg in node[2]]
        kwargs = {key: _eval(value, context, state, line) for key, value in node[3]}
        try:
            return fn(*args, **kwargs)
        except TemplateError:
            raise
        except Exception as exc:
            raise TemplateRenderError(
                f"call to {name!r} failed: {exc}", line, state.template.name
            ) from exc
    if kind == "not":
        return not _eval(node[1], context, state, line)
    if kind == "neg":
        value = _eval(node[1], context, state, line)
        if value is UNDEFINED:
            raise TemplateRenderError("cannot negate an undefined value", line, state.template.name)
        try:
            return -value
        except TypeError as exc:
            raise TemplateRenderError(str(exc), line, state.template.name) from exc
    if kind == "and":
        left = _eval(node[1], context, state, line)
        return _eval(node[2], context, state, line) if left else left
    if kind == "or":
        left = _eval(node[1], context, state, line)
        return left if left else _eval(node[2], context, state, line)
    if kind == "ternary":
        if _eval(node[2], context, state, line):
            return _eval(node[1], context, state, line)
        return _eval(node[3], context, state, line)
    if kind == "bin":
        return _eval_bin(node, context, state, line)
    raise TemplateRenderError(f"unknown expression {kind!r}", line, state.template.name)


def _eval_bin(node: Expr, context: dict[str, Any], state: _RenderState, line: int) -> Any:
    _, op, left_node, right_node = node
    left = _eval(left_node, context, state, line)
    right = _eval(right_node, context, state, line)
    if left is UNDEFINED or right is UNDEFINED:
        if op == "==":
            return left is UNDEFINED and right is UNDEFINED
        if op == "!=":
            return not (left is UNDEFINED and right is UNDEFINED)
        if op in ("<", "<=", ">", ">=", "in"):
            return False
        if op == "not in":
            return True
        raise TemplateRenderError(
            f"cannot apply {op!r} to an undefined value", line, state.template.name
        )
    try:
        if op == "==":
            return left == right
        if op == "!=":
            return left != right
        if op == "<":
            return left < right
        if op == "<=":
            return left <= right
        if op == ">":
            return left > right
        if op == ">=":
            return left >= right
        if op == "in":
            return left in right
        if op == "not in":
            return left not in right
        if op == "+":
            return left + right
        if op == "-":
            return left - right
        if op == "*":
            return left * right
        if op == "/":
            return left / right
        if op == "//":
            return left // right
        if op == "%":
            return left % right
        if op == "**":
            return left**right
    except Exception as exc:
        raise TemplateRenderError(
            f"operation {op!r} failed: {exc}", line, state.template.name
        ) from exc
    raise TemplateRenderError(f"unknown operator {op!r}", line, state.template.name)


def _render_value(value: Any, autoescape: bool) -> str:
    if value is UNDEFINED or value is None:
        return ""
    if isinstance(value, Markup):
        return str(value)
    text = str(value)
    return str(escape(text)) if autoescape else text


def _render_nodes(
    nodes: list[Any], context: dict[str, Any], state: _RenderState, out: list[str]
) -> None:
    for node in nodes:
        if isinstance(node, _Text):
            out.append(node.text)
        elif isinstance(node, _Output):
            value = _eval(node.expr, context, state, node.line)
            out.append(_render_value(value, state.autoescape))
        elif isinstance(node, _Set):
            context[node.name] = _eval(node.expr, context, state, node.line)
        elif isinstance(node, _If):
            for condition, body in node.branches:
                if _eval(condition, context, state, node.line):
                    _render_nodes(body, context, state, out)
                    break
            else:
                _render_nodes(node.else_body, context, state, out)
        elif isinstance(node, _For):
            _render_for(node, context, state, out)
        elif isinstance(node, _Include):
            name = _eval(node.expr, context, state, node.line)
            env = state.template.environment
            if env is None:
                raise TemplateRenderError(
                    "include requires an Environment", node.line, state.template.name
                )
            if not isinstance(name, str):
                raise TemplateRenderError(
                    "include name must be a string", node.line, state.template.name
                )
            included = env.get_template(name)
            if node.with_kwargs:
                # Values are evaluated in the caller's context, then
                # merged into a copy so neither the extra variables
                # nor {% set %} inside the included template leak back.
                extra = {
                    key: _eval(value, context, state, node.line) for key, value in node.with_kwargs
                }
                out.append(included._render_root({**context, **extra}, state.depth + 1))
            else:
                out.append(included._render_root(context, state.depth + 1))
        elif isinstance(node, _Component):
            out.append(_render_component(node, context, state))
        elif isinstance(node, _Block):
            _render_block(node, context, state, out)
        elif isinstance(node, _Extends):  # pragma: no cover - handled at root
            continue


def _render_component(node: _Component, context: dict[str, Any], state: _RenderState) -> str:
    name = _eval(node.expr, context, state, node.line)
    env = state.template.environment
    if env is None:
        raise TemplateRenderError(
            "component requires an Environment", node.line, state.template.name
        )
    if not isinstance(name, str):
        raise TemplateRenderError("component name must be a string", node.line, state.template.name)
    component = env.get_template(name)
    # Props are evaluated in the caller's context (before the slot
    # renders), then merged over a copy of it; the slot wins over a
    # prop or context variable also named "slot".
    props = {key: _eval(value, context, state, node.line) for key, value in node.props}
    slot_out: list[str] = []
    _render_nodes(node.body, dict(context), state, slot_out)
    component_context = {**context, **props, "slot": Markup("".join(slot_out))}
    # Depth-guarded by _render_root, like include/extends recursion.
    return component._render_root(component_context, state.depth + 1)


def _render_for(node: _For, context: dict[str, Any], state: _RenderState, out: list[str]) -> None:
    value = _eval(node.expr, context, state, node.line)
    if value is UNDEFINED or value is None:
        items: list[Any] = []
    elif isinstance(value, Mapping):
        items = list(value.keys())
    elif isinstance(value, str):
        items = list(value)
    else:
        try:
            items = list(value)
        except TypeError:
            raise TemplateRenderError(
                "for loop value is not iterable", node.line, state.template.name
            ) from None
    if not items:
        _render_nodes(node.else_body, context, state, out)
        return
    saved = {name: context.get(name, UNDEFINED) for name in [*node.targets, "loop"]}
    try:
        for index, item in enumerate(items):
            if len(node.targets) == 1:
                context[node.targets[0]] = item
            else:
                try:
                    values = list(item)
                except TypeError:
                    raise TemplateRenderError(
                        "cannot unpack loop item", node.line, state.template.name
                    ) from None
                if len(values) != len(node.targets):
                    raise TemplateRenderError(
                        "loop unpacking length mismatch", node.line, state.template.name
                    )
                context.update(dict(zip(node.targets, values, strict=True)))
            context["loop"] = {
                "index": index + 1,
                "index0": index,
                "first": index == 0,
                "last": index == len(items) - 1,
                "length": len(items),
            }
            _render_nodes(node.body, context, state, out)
    finally:
        for name, previous in saved.items():
            if previous is UNDEFINED:
                context.pop(name, None)
            else:
                context[name] = previous


def _render_block(
    node: _Block, context: dict[str, Any], state: _RenderState, out: list[str]
) -> None:
    versions = state.blocks.get(node.name, [node])
    index = 0
    if state.block_stack and state.block_stack[-1][0] == node.name:
        index = state.block_stack[-1][1] + 1
    if index >= len(versions):
        return
    out.append(_render_block_version(node.name, index, versions, context, state))


def _render_block_version(
    name: str,
    index: int,
    versions: list[_Block],
    context: dict[str, Any],
    state: _RenderState,
) -> str:
    node = versions[index]
    previous_super = context.get("super", UNDEFINED)

    def _super() -> Markup:
        if index + 1 >= len(versions):
            return Markup("")
        return Markup(_render_block_version(name, index + 1, versions, context, state))

    context["super"] = _super
    state.block_stack.append((name, index))
    try:
        out: list[str] = []
        _render_nodes(node.body, context, state, out)
        return "".join(out)
    finally:
        state.block_stack.pop()
        if previous_super is UNDEFINED:
            context.pop("super", None)
        else:
            context["super"] = previous_super


# --------------------------------------------------------------------------
# Template and Environment
# --------------------------------------------------------------------------


class Template:
    """A compiled template. ``render(context=None, **kwargs) -> str``."""

    def __init__(
        self,
        source: str,
        name: str | None = None,
        environment: Environment | None = None,
        *,
        autoescape: bool | None = None,
        filters: Mapping[str, Any] | None = None,
        callable_names: Iterable[str] | str | None = None,
    ) -> None:
        self.source = source
        self.name = name
        self.environment = environment
        if autoescape is not None:
            self.autoescape = autoescape
        elif environment is not None:
            self.autoescape = environment.autoescape
        else:
            self.autoescape = True
        base_filters = environment.filters if environment is not None else FILTERS
        self.filters: dict[str, Any] = {**base_filters, **(filters or {})}
        if callable_names is not None:
            # An explicit allowlist (even an empty one) overrides the
            # environment's; None inherits it.
            self.callable_names = _validate_callable_names(callable_names)
        elif environment is not None:
            self.callable_names = environment.callable_names
        else:
            self.callable_names = frozenset()
        tokens = _lex(source, name)
        self.nodes = _TemplateParser(tokens, name, set(self.filters), self.callable_names).parse()
        self.blocks: dict[str, _Block] = {}
        _collect_blocks(self.nodes, self.blocks, name)
        extends_nodes = [node for node in self.nodes if isinstance(node, _Extends)]
        if len(extends_nodes) > 1:
            raise TemplateSyntaxError(
                "only one extends tag is allowed", extends_nodes[1].line, name
            )
        self.extends: _Extends | None = extends_nodes[0] if extends_nodes else None
        if self.extends is not None:
            for node in self.nodes:
                if node is self.extends:
                    break
                if isinstance(node, _Text) and node.text.strip() == "":
                    continue
                raise TemplateSyntaxError(
                    "extends must be the first tag in the template", self.extends.line, name
                )

    def render(self, context: Mapping[str, Any] | None = None, **kwargs: Any) -> str:
        ctx: dict[str, Any] = dict(context or {})
        ctx.update(kwargs)
        return self._render_root(ctx, depth=0)

    def _render_root(self, context: dict[str, Any], depth: int) -> str:
        if depth > _MAX_DEPTH:
            raise TemplateRenderError(
                "template recursion limit exceeded (include/extends cycle?)", None, self.name
            )
        chain: list[Template] = [self]
        current = self
        probe_state = _RenderState(template=self, autoescape=self.autoescape, depth=depth)
        while current.extends is not None:
            if current.environment is None:
                raise TemplateRenderError(
                    "extends requires an Environment", current.extends.line, current.name
                )
            parent_name = _eval(current.extends.expr, context, probe_state, current.extends.line)
            if not isinstance(parent_name, str):
                raise TemplateRenderError(
                    "extends name must be a string", current.extends.line, current.name
                )
            parent = current.environment.get_template(parent_name)
            if any(parent is seen for seen in chain):
                raise TemplateRenderError(
                    f"circular template inheritance involving {parent_name!r}",
                    current.extends.line,
                    current.name,
                )
            chain.append(parent)
            current = parent
            if len(chain) > _MAX_DEPTH:
                raise TemplateRenderError("template inheritance chain too deep", None, self.name)
        blocks: dict[str, list[_Block]] = {}
        for template in chain:  # most-derived first
            for block_name, block_node in template.blocks.items():
                blocks.setdefault(block_name, []).append(block_node)
        root = chain[-1]
        state = _RenderState(template=root, autoescape=root.autoescape, depth=depth, blocks=blocks)
        out: list[str] = []
        _render_nodes(root.nodes, context, state, out)
        return "".join(out)


class Environment:
    """Template registry: in-memory dict and/or a directory of files.

    Dict templates take precedence over files.  File templates are
    cached and reloaded when their mtime changes (unless
    ``cache=False``).  Names that would escape ``directory`` raise
    :class:`TemplateNotFound`.

    Both caches are bounded LRU (``cache_size`` entries each, default
    128; Milestone 10) so a long-running process rendering many
    distinct template names cannot grow without limit.

    ``callable_names`` allowlists plain helper names templates may
    call, e.g. ``Environment(callable_names={"url", "csrf"})`` enables
    ``{{ url('posts.show', id=post.id) }}``; the callables themselves
    are supplied per render in the context.  Every template created
    by this environment (dict, file, ``from_string``, include and
    component targets) inherits the allowlist.
    """

    def __init__(
        self,
        templates: Mapping[str, str] | None = None,
        directory: str | Path | None = None,
        *,
        autoescape: bool = True,
        cache: bool = True,
        cache_size: int = 128,
        filters: Mapping[str, Any] | None = None,
        callable_names: Iterable[str] | str | None = None,
    ) -> None:
        self.templates: dict[str, str] = dict(templates or {})
        self.directory = Path(directory) if directory is not None else None
        self.autoescape = autoescape
        self.cache = cache
        self.cache_size = max(1, cache_size)
        self.filters: dict[str, Any] = {**FILTERS, **(filters or {})}
        self.callable_names = _validate_callable_names(callable_names)
        self._dict_cache: OrderedDict[str, Template] = OrderedDict()
        self._file_cache: OrderedDict[str, tuple[int, Template]] = OrderedDict()

    def _cache_put(self, cache: OrderedDict, name: str, value: Any) -> None:  # type: ignore[type-arg]
        cache[name] = value
        cache.move_to_end(name)
        while len(cache) > self.cache_size:
            cache.popitem(last=False)

    def get_template(self, name: str) -> Template:
        if name in self.templates:
            if self.cache and name in self._dict_cache:
                self._dict_cache.move_to_end(name)
                return self._dict_cache[name]
            template = Template(self.templates[name], name=name, environment=self)
            if self.cache:
                self._cache_put(self._dict_cache, name, template)
            return template
        if self.directory is not None:
            return self._get_file_template(name)
        raise TemplateNotFound(name)

    def _get_file_template(self, name: str) -> Template:
        assert self.directory is not None
        base = self.directory.resolve()
        path = (base / name).resolve()
        if not path.is_relative_to(base) or not path.is_file():
            raise TemplateNotFound(name)
        mtime_ns = path.stat().st_mtime_ns
        if self.cache and name in self._file_cache:
            cached_mtime, cached = self._file_cache[name]
            if cached_mtime == mtime_ns:
                self._file_cache.move_to_end(name)
                return cached
        template = Template(path.read_text(encoding="utf-8"), name=name, environment=self)
        if self.cache:
            self._cache_put(self._file_cache, name, (mtime_ns, template))
        return template

    def render(self, name: str, context: Mapping[str, Any] | None = None, /, **kwargs: Any) -> str:
        # Positional-only so a context variable may itself be called "name".
        return self.get_template(name).render(context, **kwargs)

    def from_string(self, source: str, name: str | None = None) -> Template:
        return Template(source, name=name, environment=self)
