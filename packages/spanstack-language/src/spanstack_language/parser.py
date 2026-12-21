"""Recursive-descent / Pratt parser for the Spanstack language.

``parse(source, filename)`` lexes and parses a whole file, raising
:class:`SpanstackSyntaxError` with *all* collected diagnostics (lexer and
parser) when anything is wrong.  The parser recovers at declaration /
statement boundaries and keeps going, capping reports at 20 diagnostics.
``Parser(tokens, filename).parse_program()`` is the lower-level entry
point: it always returns a (possibly partial) :class:`Program` and leaves
diagnostics in ``Parser.diagnostics``.

Grammar sketch (semicolons are optional everywhere; ``{...}`` blocks may
be replaced by a single statement after ``if``/``while``/``for``/``else``/
``try``/``catch``/``finally`` as a leniency)::

    program     := [module dotted.name] item*
    item        := import | declaration | statement
    import      := import [python:]dotted.name [as name]
                 | from [python:]dotted.name import name [as name] (, ...)*
    declaration := decorator* [public|private] [static] [async] (
                     function name(params) [-> Type] (block | ;)
                   | class Name [extends Base] [implements I, ...] { member* }
                   | struct/trait Name [extends ..] [implements ..] { member* }
                   | interface Name [extends I, ...] { signature* }
                   | enum Name { Variant [= expr] (,|;)* } )
    member      := decorator* [public|private] [static] [async] (
                     function name(params) [-> Type] (block | ;)
                   | name(params) [-> Type] (block | ;)      # shorthand method
                   | name [: Type] [= expr] )                # field
    statement   := let|var|const name [: Type] [= expr]
                 | if expr block [else (if ... | block)]
                 | while expr block
                 | for name in expr block        # parens optional: for (n in xs)
                 | return [expr]                 # expr must start on same line
                 | break | continue | throw expr
                 | try block (catch [(name [: Type]) | name] block)* [finally block]
                 | block | expr-or-assignment
    decorator   := @dotted.name [(args)]

Expressions use Pratt precedence, loosest to tightest: assignment
(right-assoc, ``= += -= *= /= %=``) < ternary ``?:`` < ``??`` (right) <
``||``/``or`` < ``&&``/``and`` < equality ``== != is`` (``is not``
desugars to ``!(a is b)``) < comparison ``< <= > >= in`` (``not in``
likewise) < range ``..`` < additive < multiplicative ``* / // %`` <
power ``**`` (right) < unary ``- ! not await`` < postfix call / member /
``?.`` optional member / index.  ``and``/``or``/``not`` normalize to
``&&``/``||``/``!`` in the AST.  ``-2 ** 2`` is ``-(2 ** 2)`` and
``2 ** -2`` is allowed, as in Python.

Lambdas: ``fn(params) => expr|block``, ``async fn(params) => ...``,
``(params) => ...``, ``async (params) => ...`` and bare ``x => expr``.
Match expressions: ``match expr { pattern [if guard] => expr|block, ... }``
with literal (incl. negative numbers), name/``_``/dotted-name, list and
``|`` or-patterns.  ``new Foo(args)`` is ``Call(Name("Foo"), ...)``;
``this``/``super`` are ``Name`` nodes.  Dict literals accept identifier
keys (``{success: true}`` means ``{"success": true}``) and shorthand
entries (``{users}`` means ``{"users": users}``).  Call arguments accept
``name=value`` (and ``name: value``) keyword arguments.  Types are
``Name``, ``dotted.Name``, ``List[Int]`` / ``Dict[String, Int]`` (``<...>``
also accepted), ``T?`` optional, and ``T[]`` as sugar for ``List[T]``.
Variadic parameters are written ``...name`` (``name...`` also accepted).
A bare ``name: Type [= expr]`` statement is a ``let`` declaration, and a
bare assignment declares its target (semantic analysis decides scope).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from spanstack_language.ast_nodes import (
    Assign,
    Await,
    Binary,
    Block,
    Break,
    Call,
    Catch,
    ClassDecl,
    Continue,
    DictLit,
    EnumDecl,
    ExprStmt,
    FieldDecl,
    ForIn,
    FunctionDecl,
    If,
    Import,
    Index,
    InterfaceDecl,
    InterpolatedString,
    Lambda,
    ListLit,
    ListPattern,
    Literal,
    LiteralPattern,
    Match,
    MatchArm,
    Member,
    Name,
    NamePattern,
    Node,
    OrPattern,
    Param,
    Program,
    Return,
    Ternary,
    Throw,
    Try,
    TypeExpr,
    Unary,
    VarDecl,
    While,
)
from spanstack_language.diagnostics import Diagnostic, Span, SpanstackSyntaxError
from spanstack_language.lexer import Lexer, Token

__all__ = [
    "MAX_DIAGNOSTICS",
    "Parser",
    "parse",
]

MAX_DIAGNOSTICS = 20
_MAX_DEPTH = 150

_ASSIGN_OPS = frozenset({"=", "+=", "-=", "*=", "/=", "%="})

# Binary operators: token type (or keyword value) -> (AST op, left bp, right bp).
# Higher binding power binds tighter; right bp < left bp means right-assoc.
_BINARY_OPS: dict[str, tuple[str, int, int]] = {
    "??": ("??", 4, 3),
    "||": ("||", 6, 7),
    "or": ("||", 6, 7),
    "&&": ("&&", 8, 9),
    "and": ("&&", 8, 9),
    "==": ("==", 10, 11),
    "!=": ("!=", 10, 11),
    "is": ("is", 10, 11),
    "<": ("<", 12, 13),
    "<=": ("<=", 12, 13),
    ">": (">", 12, 13),
    ">=": (">=", 12, 13),
    "in": ("in", 12, 13),
    "..": ("..", 14, 15),
    "+": ("+", 16, 17),
    "-": ("-", 16, 17),
    "*": ("*", 18, 19),
    "/": ("/", 18, 19),
    "//": ("//", 18, 19),
    "%": ("%", 18, 19),
    "**": ("**", 22, 21),
}
_ASSIGN_BP = 2
_TERNARY_BP = 3
_UNARY_BP = 20  # operand of -/!/not: tighter than *, looser than **
_AWAIT_BP = 23  # operand of await: postfix only

_SYNC_KEYWORDS = frozenset(
    {
        "module",
        "import",
        "from",
        "class",
        "interface",
        "enum",
        "struct",
        "trait",
        "function",
        "async",
        "public",
        "private",
        "static",
        "let",
        "var",
        "const",
        "if",
        "else",
        "while",
        "for",
        "return",
        "break",
        "continue",
        "try",
        "catch",
        "finally",
        "throw",
    }
)

_EXPR_START_KEYWORDS = frozenset(
    {"true", "false", "null", "this", "super", "new", "match", "fn", "async", "await", "not"}
)


class _ParseError(Exception):
    """Internal control flow: one diagnostic, recover at a boundary."""

    def __init__(self, diagnostic: Diagnostic) -> None:
        super().__init__(diagnostic.message)
        self.diagnostic = diagnostic


class Parser:
    """Parses a token list into a :class:`Program`.

    Never raises for syntax problems: ``parse_program`` returns the best
    partial tree and accumulates :class:`Diagnostic` objects in
    ``self.diagnostics``.
    """

    def __init__(
        self,
        tokens: list[Token],
        filename: str = "<spanstack>",
        source: str | None = None,
    ) -> None:
        self.tokens = tokens
        self.filename = filename
        self.source = source
        self.diagnostics: list[Diagnostic] = []
        self._pos = 0
        self._depth = 0
        # >0 while parsing a match guard, where a bare `x =>` must not be
        # read as a lambda (the `=>` ends the guard).  Reset inside
        # brackets/calls so `if f(x => x > 0) => ...` still works.
        self._no_bare_lambda = 0

    # -- token helpers ---------------------------------------------------------

    @property
    def _cur(self) -> Token:
        return self.tokens[min(self._pos, len(self.tokens) - 1)]

    def _peek(self, ahead: int = 1) -> Token:
        return self.tokens[min(self._pos + ahead, len(self.tokens) - 1)]

    def _at(self, token_type: str) -> bool:
        return self._cur.type == token_type

    def _at_keyword(self, word: str) -> bool:
        return self._cur.type == "KEYWORD" and self._cur.value == word

    def _peek_keyword(self, ahead: int, word: str) -> bool:
        tok = self._peek(ahead)
        return tok.type == "KEYWORD" and tok.value == word

    def _advance(self) -> Token:
        tok = self._cur
        if self._pos < len(self.tokens) - 1:
            self._pos += 1
        return tok

    def _match(self, token_type: str) -> Token | None:
        if self._at(token_type):
            return self._advance()
        return None

    def _match_keyword(self, word: str) -> Token | None:
        if self._at_keyword(word):
            return self._advance()
        return None

    def _prev_span(self) -> Span:
        return self.tokens[max(self._pos - 1, 0)].span

    def _span_from(self, start: Span) -> Span:
        return start.merge(self._prev_span())

    @staticmethod
    def _node_span(node: Node, fallback: Span) -> Span:
        return node.span if node.span is not None else fallback

    # -- errors ------------------------------------------------------------------

    def _fail(
        self,
        code: str,
        message: str,
        token: Token | None = None,
        hint: str | None = None,
    ) -> _ParseError:
        tok = token if token is not None else self._cur
        return _ParseError(Diagnostic("error", code, message, tok.span, hint))

    def _record(self, diagnostic: Diagnostic) -> None:
        if len(self.diagnostics) < MAX_DIAGNOSTICS:
            self.diagnostics.append(diagnostic)

    def _expect(self, token_type: str, what: str | None = None) -> Token:
        if self._at(token_type):
            return self._advance()
        expected = what if what is not None else f"'{token_type}'"
        raise self._fail(
            "SS2001",
            f"expected {expected} but found {self._cur.describe()}",
            hint="check for a missing or extra bracket" if token_type in ")]}" else None,
        )

    def _expect_keyword(self, word: str) -> Token:
        if self._at_keyword(word):
            return self._advance()
        raise self._fail(
            "SS2001",
            f"expected '{word}' but found {self._cur.describe()}",
        )

    def _expect_ident(self, what: str = "a name") -> Token:
        if self._at("IDENT"):
            return self._advance()
        if self._at("KEYWORD"):
            raise self._fail(
                "SS2005",
                f"expected {what} but found the keyword '{self._cur.value}'",
                hint="keywords cannot be used as names; choose a different name",
            )
        raise self._fail(
            "SS2005",
            f"expected {what} but found {self._cur.describe()}",
        )

    def _synchronize(self) -> None:
        """Skip tokens to the next declaration/statement boundary."""
        while not self._at("EOF"):
            if self._at(";"):
                self._advance()
                return
            if self._at("}"):
                return
            if self._cur.type == "KEYWORD" and self._cur.value in _SYNC_KEYWORDS:
                return
            self._advance()

    @contextmanager
    def _nest(self) -> Iterator[None]:
        self._depth += 1
        try:
            if self._depth > _MAX_DEPTH:
                raise self._fail(
                    "SS2011",
                    "code is nested too deeply",
                    hint="split deeply nested expressions or blocks into smaller pieces",
                )
            yield
        finally:
            self._depth -= 1

    # -- program -------------------------------------------------------------------

    def parse_program(self) -> Program:
        start = self._cur.span
        module: str | None = None
        imports: list[Import] = []
        body: list[Node] = []
        if self._at_keyword("module"):
            try:
                module = self._parse_module_decl()
            except _ParseError as err:
                self._record(err.diagnostic)
                self._synchronize()
        while not self._at("EOF"):
            if self._match(";"):
                continue
            if len(self.diagnostics) >= MAX_DIAGNOSTICS:
                break
            before = self._pos
            try:
                if self._at_keyword("import") or self._at_keyword("from"):
                    imports.append(self._parse_import())
                elif self._at_keyword("module"):
                    raise self._fail(
                        "SS2002",
                        "'module' declaration must be the first thing in the file",
                        hint="move the module declaration to the top",
                    )
                else:
                    item = self._parse_item(context="top")
                    if item is not None:
                        body.append(item)
            except _ParseError as err:
                self._record(err.diagnostic)
                self._synchronize()
                if self._pos == before and not self._at("EOF"):
                    self._advance()  # guarantee progress
            self._match(";")
        program = Program(module, imports, body)
        program.span = self._span_from(start) if body or imports or module else start
        return program

    def parse_expression_only(self) -> Node:
        """Parse a single expression and require end of input.

        Used for string-interpolation sub-expressions.  Raises the
        internal parse error; callers outside this module should use
        :func:`parse` instead.
        """
        expr = self._parse_expr()
        if not self._at("EOF"):
            raise self._fail(
                "SS2002",
                f"unexpected {self._cur.describe()} after expression",
            )
        return expr

    def _parse_module_decl(self) -> str:
        self._advance()  # module
        name = self._parse_dotted_name("a module name")
        self._match(";")
        return name

    def _parse_import(self) -> Import:
        start = self._cur.span
        if self._match_keyword("from"):
            python = self._parse_python_prefix()
            path = self._parse_dotted_name("a module path", allow_keyword_first=python)
            self._expect_keyword("import")
            names: list[tuple[str, str | None]] = []
            parenthesized = self._match("(") is not None
            while True:
                if self._match("*"):
                    names.append(("*", None))
                else:
                    name_tok = self._parse_name_token("an imported name")
                    alias = None
                    if self._match_keyword("as"):
                        alias = self._expect_ident("an import alias").value
                    names.append((name_tok, alias))
                if not self._match(","):
                    break
                if parenthesized and self._at(")"):
                    break
                if not parenthesized and self._at("EOF"):
                    break
            if parenthesized:
                self._expect(")")
            node = Import(path, None, python, names)
        else:
            self._expect_keyword("import")
            python = self._parse_python_prefix()
            path = self._parse_dotted_name("a module path", allow_keyword_first=python)
            alias = None
            if self._match_keyword("as"):
                alias = self._expect_ident("an import alias").value
            node = Import(path, alias, python, None)
        self._match(";")
        node.span = self._span_from(start)
        return node

    def _parse_python_prefix(self) -> bool:
        """Consume a ``python:`` import prefix if present."""
        if self._cur.type == "IDENT" and self._cur.value == "python" and self._peek().type == ":":
            self._advance()
            self._advance()
            return True
        return False

    def _parse_name_token(self, what: str) -> str:
        """A name that may also be a keyword (imported/member names)."""
        if self._at("IDENT") or self._at("KEYWORD"):
            return str(self._advance().value)
        raise self._fail(
            "SS2005",
            f"expected {what} but found {self._cur.describe()}",
        )

    def _parse_dotted_name(self, what: str = "a name", *, allow_keyword_first: bool = False) -> str:
        if allow_keyword_first:
            first = self._parse_name_token(what)
            if first in ("as", "import", "from"):
                raise self._fail("SS2005", f"expected {what} but found '{first}'")
        else:
            first = str(self._expect_ident(what).value)
        parts = [first]
        while self._at(".") and self._peek().type in ("IDENT", "KEYWORD"):
            self._advance()  # .
            parts.append(str(self._advance().value))
        return ".".join(parts)

    # -- items: declarations and statements --------------------------------------
    #
    # context is "top" (file level), "block" (inside a block; nested
    # declarations allowed), "member" (class/struct/trait body) or
    # "interface" (interface body, method signatures only).

    def _parse_item(self, context: str) -> Node | None:
        start = self._cur.span
        decorators = self._parse_decorators()
        visibility = "public"
        is_static = False
        is_async = False
        saw_modifier = False
        while True:
            if self._at_keyword("public") or self._at_keyword("private"):
                visibility = str(self._advance().value)
                saw_modifier = True
            elif self._at_keyword("static"):
                self._advance()
                is_static = True
                saw_modifier = True
            elif self._at_keyword("async") and self._async_starts_declaration(context):
                self._advance()
                is_async = True
                saw_modifier = True
            else:
                break

        if self._at_keyword("function"):
            return self._parse_function_decl(start, decorators, visibility, is_static, is_async)
        for kind in ("class", "struct", "trait"):
            if self._at_keyword(kind):
                self._reject_member_modifiers(saw_modifier, kind)
                return self._parse_class_like(kind, start, decorators)
        if self._at_keyword("interface"):
            self._reject_member_modifiers(saw_modifier, "interface")
            return self._parse_interface(start, decorators)
        if self._at_keyword("enum"):
            self._reject_member_modifiers(saw_modifier, "enum")
            return self._parse_enum(start, decorators)

        if context in ("member", "interface"):
            return self._parse_member_rest(
                context, start, decorators, visibility, is_static, is_async
            )

        if decorators or saw_modifier:
            raise self._fail(
                "SS2002",
                f"unexpected {self._cur.describe()} after "
                + ("a decorator" if decorators else "a modifier"),
                hint="decorators and public/private/static/async precede a declaration",
            )
        return self._parse_statement()

    def _reject_member_modifiers(self, saw_modifier: bool, kind: str) -> None:
        if saw_modifier:
            raise self._fail(
                "SS2002",
                f"'{kind}' declarations cannot have public/private/static/async modifiers",
            )

    def _async_starts_declaration(self, context: str) -> bool:
        """``async function`` always declares; in a class body
        ``async name(...)`` is a shorthand async method.  ``async fn``,
        ``async (params) =>`` and ``async x =>`` are lambda expressions."""
        if self._peek_keyword(1, "function"):
            return True
        return (
            context in ("member", "interface")
            and self._peek().type == "IDENT"
            and self._peek(2).type == "("
        )

    def _parse_decorators(self) -> list[Node]:
        decorators: list[Node] = []
        while self._at("@"):
            start = self._advance().span
            name = self._parse_dotted_name("a decorator name")
            node: Node = self._name_chain(name, start)
            if self._at("("):
                args, kwargs = self._parse_call_args()
                node = Call(node, args, kwargs)
                node.span = self._span_from(start)
            decorators.append(node)
        return decorators

    @staticmethod
    def _name_chain(dotted: str, span: Span) -> Node:
        parts = dotted.split(".")
        node: Node = Name(parts[0], span=span)
        for part in parts[1:]:
            node = Member(node, part, span=span)
        return node

    def _parse_member_rest(
        self,
        context: str,
        start: Span,
        decorators: list[Node],
        visibility: str,
        is_static: bool,
        is_async: bool,
    ) -> Node:
        # `let/var/const name: Type = expr` as a field (leniency).
        if (
            context == "member"
            and self._cur.type == "KEYWORD"
            and self._cur.value
            in (
                "let",
                "var",
                "const",
            )
        ):
            self._advance()
            if decorators:
                self._warn_decorators_dropped(decorators, "fields")
            return self._parse_field(start, visibility, is_static)
        if not self._at("IDENT"):
            what = "a method signature" if context == "interface" else "a method or field"
            raise self._fail(
                "SS2002",
                f"expected {what} but found {self._cur.describe()}",
            )
        # Shorthand method: name(params) [-> Type] (block | ;)
        if self._peek().type == "(":
            name = str(self._advance().value)
            params = self._parse_params()
            return_type = self._parse_return_type()
            body = self._parse_optional_body()
            node = FunctionDecl(
                name,
                params,
                return_type,
                body,
                is_async,
                decorators,
                visibility,
                is_static,
            )
            node.span = self._span_from(start)
            return node
        if context == "interface":
            raise self._fail(
                "SS2002",
                "interfaces declare method signatures, not fields",
                hint="write e.g. 'function name() -> Type;'",
            )
        if decorators:
            self._warn_decorators_dropped(decorators, "fields")
        if is_async:
            raise self._fail(
                "SS2002",
                "fields cannot be async",
                hint="remove 'async', or declare a method with 'function'",
            )
        return self._parse_field(start, visibility, is_static)

    def _warn_decorators_dropped(self, decorators: list[Node], what: str) -> None:
        self._record(
            Diagnostic(
                "warning",
                "SS2012",
                f"decorators on {what} are not supported and were ignored",
                decorators[0].span,
                "move the decorator to a function or class declaration",
            )
        )

    def _parse_field(self, start: Span, visibility: str, is_static: bool) -> FieldDecl:
        name = str(self._expect_ident("a field name").value)
        type_expr = None
        if self._match(":"):
            type_expr = self._parse_type()
        default = None
        if self._match("="):
            default = self._parse_expr()
        self._match(";")
        node = FieldDecl(name, type_expr, default, visibility, is_static)
        node.span = self._span_from(start)
        return node

    def _parse_function_decl(
        self,
        start: Span,
        decorators: list[Node],
        visibility: str,
        is_static: bool,
        is_async: bool,
    ) -> FunctionDecl:
        self._expect_keyword("function")
        name = str(self._expect_ident("a function name").value)
        params = self._parse_params()
        return_type = self._parse_return_type()
        body = self._parse_optional_body()
        node = FunctionDecl(
            name, params, return_type, body, is_async, decorators, visibility, is_static
        )
        node.span = self._span_from(start)
        return node

    def _parse_optional_body(self) -> Block | None:
        if self._at("{"):
            return self._parse_block()
        self._match(";")
        return None

    def _parse_return_type(self) -> TypeExpr | None:
        if self._match("->"):
            return self._parse_type()
        return None

    def _parse_params(self) -> list[Param]:
        self._expect("(", "'(' before the parameter list")
        params: list[Param] = []
        while not self._at(")"):
            if self._at("EOF"):
                raise self._fail(
                    "SS2001",
                    "expected ')' but found end of file",
                    hint="check for a missing closing bracket",
                )
            params.append(self._parse_param())
            if not self._match(","):
                break
        self._expect(")")
        return params

    def _parse_param(self) -> Param:
        start = self._cur.span
        variadic = self._match("...") is not None
        name = str(self._expect_ident("a parameter name").value)
        if self._match("..."):
            variadic = True
        type_expr = None
        if self._match(":"):
            type_expr = self._parse_type()
        default = None
        if self._match("="):
            default = self._parse_expr()
        node = Param(name, type_expr, default, variadic)
        node.span = self._span_from(start)
        return node

    def _parse_class_like(self, kind: str, start: Span, decorators: list[Node]) -> ClassDecl:
        self._advance()  # class/struct/trait keyword
        name = str(self._expect_ident(f"a {kind} name").value)
        bases: list[str] = []
        interfaces: list[str] = []
        while self._at_keyword("extends") or self._at_keyword("implements"):
            clause = str(self._advance().value)
            names = [self._parse_dotted_name(f"a name after '{clause}'")]
            while self._match(","):
                names.append(self._parse_dotted_name(f"a name after '{clause}'"))
            if clause == "extends":
                bases.extend(names)
            else:
                interfaces.extend(names)
        self._expect("{", f"'{{' to open the {kind} body")
        members = self._parse_member_list(context="member")
        self._expect("}", f"'}}' to close the {kind} body")
        node = ClassDecl(name, bases, interfaces, members, kind, decorators)
        node.span = self._span_from(start)
        return node

    def _parse_interface(self, start: Span, decorators: list[Node]) -> InterfaceDecl:
        self._advance()  # interface
        name = str(self._expect_ident("an interface name").value)
        extends: list[str] = []
        if self._match_keyword("extends"):
            extends.append(self._parse_dotted_name("an interface name after 'extends'"))
            while self._match(","):
                extends.append(self._parse_dotted_name("an interface name after 'extends'"))
        self._expect("{", "'{' to open the interface body")
        methods: list[FunctionDecl] = []
        for member in self._parse_member_list(context="interface"):
            if isinstance(member, FunctionDecl):
                methods.append(member)
        self._expect("}", "'}' to close the interface body")
        node = InterfaceDecl(name, methods, extends, decorators)
        node.span = self._span_from(start)
        return node

    def _parse_member_list(self, context: str) -> list[Node]:
        members: list[Node] = []
        while not self._at("}") and not self._at("EOF"):
            if self._match(";"):
                continue
            if len(self.diagnostics) >= MAX_DIAGNOSTICS:
                break
            before = self._pos
            try:
                member = self._parse_item(context=context)
                if member is not None:
                    members.append(member)
            except _ParseError as err:
                self._record(err.diagnostic)
                self._synchronize()
                if self._pos == before and not self._at("EOF") and not self._at("}"):
                    self._advance()
            self._match(";")
        return members

    def _parse_enum(self, start: Span, decorators: list[Node]) -> EnumDecl:
        self._advance()  # enum
        name = str(self._expect_ident("an enum name").value)
        self._expect("{", "'{' to open the enum body")
        variants: list[tuple[str, Node | None]] = []
        while not self._at("}") and not self._at("EOF"):
            if self._match(",") or self._match(";"):
                continue
            if len(self.diagnostics) >= MAX_DIAGNOSTICS:
                break
            before = self._pos
            try:
                variant = str(self._expect_ident("an enum variant name").value)
                value: Node | None = None
                if self._match("="):
                    value = self._parse_expr()
                variants.append((variant, value))
            except _ParseError as err:
                self._record(err.diagnostic)
                self._synchronize()
                if self._pos == before and not self._at("EOF") and not self._at("}"):
                    self._advance()
            self._match(",")
            self._match(";")
        self._expect("}", "'}' to close the enum body")
        node = EnumDecl(name, variants, decorators)
        node.span = self._span_from(start)
        return node

    # -- types ---------------------------------------------------------------------

    def _parse_type(self) -> TypeExpr:
        start = self._cur.span
        if self._match("("):
            inner = self._parse_type()
            self._expect(")", "')' after the parenthesized type")
            node = inner
        else:
            name = self._parse_dotted_name("a type name")
            args: list[TypeExpr] = []
            # `T[]` is list sugar (handled below), not empty type arguments.
            if (self._at("[") and self._peek().type != "]") or self._at("<"):
                closer = "]" if self._at("[") else ">"
                self._advance()
                while True:
                    args.append(self._parse_type())
                    if not self._match(","):
                        break
                self._expect(closer, f"'{closer}' after the type arguments")
            node = TypeExpr(name, args, False)
        # `T[]` sugar for List[T] (only when not already generic args above:
        # `List[Int][]` is a list of lists and also lands here).
        while self._at("[") and self._peek().type == "]":
            self._advance()
            self._advance()
            node = TypeExpr("List", [node], False)
        if self._match("?"):
            node = TypeExpr(node.name, node.args, True)
        node.span = self._span_from(start)
        return node

    @staticmethod
    def _render_type(type_expr: TypeExpr) -> str:
        text = type_expr.name
        if type_expr.args:
            inner = ", ".join(Parser._render_type(arg) for arg in type_expr.args)
            text = f"{text}[{inner}]"
        if type_expr.optional:
            text += "?"
        return text

    # -- statements ------------------------------------------------------------------

    def _parse_block(self) -> Block:
        start = self._expect("{", "'{' to open a block").span
        statements: list[Node] = []
        with self._nest():
            while not self._at("}") and not self._at("EOF"):
                if self._match(";"):
                    continue
                if len(self.diagnostics) >= MAX_DIAGNOSTICS:
                    break
                before = self._pos
                try:
                    item = self._parse_item(context="block")
                    if item is not None:
                        statements.append(item)
                except _ParseError as err:
                    self._record(err.diagnostic)
                    self._synchronize()
                    if self._pos == before and not self._at("EOF") and not self._at("}"):
                        self._advance()
                self._match(";")
        if self._at("}"):
            self._advance()
        else:
            self._record(
                Diagnostic(
                    "error",
                    "SS2001",
                    "expected '}' but found end of file",
                    self._cur.span,
                    "check for a missing closing brace",
                )
            )
        node = Block(statements)
        node.span = self._span_from(start)
        return node

    def _parse_block_or_statement(self) -> Block:
        if self._at("{"):
            return self._parse_block()
        start = self._cur.span
        item = self._parse_item(context="block")
        node = Block([item] if item is not None else [])
        node.span = self._span_from(start)
        return node

    def _parse_statement(self) -> Node | None:
        start = self._cur.span
        if self._at("{"):
            return self._parse_block()
        if self._cur.type == "KEYWORD":
            word = self._cur.value
            if word in ("let", "var", "const"):
                return self._parse_var_decl()
            if word == "if":
                return self._parse_if()
            if word == "while":
                self._advance()
                cond = self._parse_expr()
                body = self._parse_block_or_statement()
                node: Node = While(cond, body)
                node.span = self._span_from(start)
                return node
            if word == "for":
                return self._parse_for()
            if word == "return":
                return self._parse_return()
            if word in ("break", "continue"):
                return self._parse_break_continue()
            if word == "throw":
                self._advance()
                expr = self._parse_expr()
                node = Throw(expr)
                node.span = self._span_from(start)
                return node
            if word == "try":
                return self._parse_try()
            if word in ("import", "from"):
                return self._parse_import()
            if word == "module":
                raise self._fail(
                    "SS2002",
                    "'module' declaration must be the first thing in the file",
                )
        # Bare typed declaration: `name: Type [= expr]` is a `let`.
        if self._at("IDENT") and self._peek().type == ":":
            name = str(self._advance().value)
            self._advance()  # :
            type_expr = self._parse_type()
            initializer = None
            if self._match("="):
                initializer = self._parse_expr()
            node = VarDecl(name, type_expr, initializer, "let")
            node.span = self._span_from(start)
            return node
        expr = self._parse_expr()
        if isinstance(expr, Assign):
            return expr
        node = ExprStmt(expr)
        node.span = self._span_from(start)
        return node

    def _parse_var_decl(self) -> VarDecl:
        start = self._cur.span
        kind = str(self._advance().value)  # let/var/const
        name = str(self._expect_ident(f"a variable name after '{kind}'").value)
        type_expr = None
        if self._match(":"):
            type_expr = self._parse_type()
        initializer = None
        if self._match("="):
            initializer = self._parse_expr()
        node = VarDecl(name, type_expr, initializer, kind)
        node.span = self._span_from(start)
        return node

    def _parse_if(self) -> If:
        start = self._expect_keyword("if").span
        cond = self._parse_expr()
        then_branch = self._parse_block_or_statement()
        else_branch: Block | If | None = None
        if self._match_keyword("else"):
            if self._at_keyword("if"):
                else_branch = self._parse_if()
            else:
                else_branch = self._parse_block_or_statement()
        node = If(cond, then_branch, else_branch)
        node.span = self._span_from(start)
        return node

    def _parse_for(self) -> ForIn:
        start = self._expect_keyword("for").span
        parenthesized = (
            self._at("(") and self._peek().type == "IDENT" and self._peek_keyword(2, "in")
        )
        if parenthesized:
            self._advance()  # (
        var = str(self._expect_ident("a loop variable name").value)
        self._expect_keyword("in")
        iterable = self._parse_expr()
        if parenthesized:
            self._expect(")", "')' after the for-loop header")
        body = self._parse_block_or_statement()
        node = ForIn(var, iterable, body)
        node.span = self._span_from(start)
        return node

    def _parse_return(self) -> Return:
        start_tok = self._expect_keyword("return")
        value: Node | None = None
        # The value must start on the same line: with optional semicolons,
        # `return` alone on a line returns null rather than swallowing
        # the next statement as its value.
        if self._cur.span.line == start_tok.span.line and self._can_start_expr():
            value = self._parse_expr()
        node = Return(value)
        node.span = self._span_from(start_tok.span)
        return node

    def _can_start_expr(self) -> bool:
        tok = self._cur
        if tok.type in ("INT", "FLOAT", "STRING", "IDENT", "(", "[", "{", "-", "!"):
            return True
        return tok.type == "KEYWORD" and tok.value in _EXPR_START_KEYWORDS

    def _parse_break_continue(self) -> Node:
        tok = self._advance()
        if self._at("IDENT") and self._cur.span.line == tok.span.line:
            label = self._advance()
            self._record(
                Diagnostic(
                    "error",
                    "SS2002",
                    f"labels after '{tok.value}' are not supported",
                    label.span,
                    f"remove the label '{label.value}'",
                )
            )
        node: Node = Break() if tok.value == "break" else Continue()
        node.span = self._span_from(tok.span)
        return node

    def _parse_try(self) -> Try:
        start = self._expect_keyword("try").span
        body = self._parse_block_or_statement()
        catches: list[Catch] = []
        while self._at_keyword("catch"):
            catches.append(self._parse_catch())
        finally_body: Block | None = None
        if self._match_keyword("finally"):
            finally_body = self._parse_block_or_statement()
        if not catches and finally_body is None:
            self._record(
                Diagnostic(
                    "error",
                    "SS2002",
                    "'try' needs at least one 'catch' or a 'finally'",
                    Span(self.filename, start.line, start.col, start.end_line, start.end_col),
                    "add a catch block to handle errors",
                )
            )
        node = Try(body, catches, finally_body)
        node.span = self._span_from(start)
        return node

    def _parse_catch(self) -> Catch:
        start = self._expect_keyword("catch").span
        name: str | None = None
        type_name: str | None = None
        if self._match("("):
            if not self._at(")"):
                first = str(self._expect_ident("an error variable name").value)
                if self._match(":"):
                    name = first
                    type_name = self._render_type(self._parse_type())
                elif self._at("IDENT"):
                    # Java-style `catch (Error e)`.
                    type_name = first
                    name = str(self._advance().value)
                else:
                    name = first
            self._expect(")", "')' after the catch variable")
        elif self._at("IDENT"):
            name = str(self._advance().value)
            if self._match(":"):
                type_name = self._render_type(self._parse_type())
        body = self._parse_block_or_statement()
        node = Catch(name, type_name, body)
        node.span = self._span_from(start)
        return node

    # -- expressions -----------------------------------------------------------------

    def _parse_expr(self, min_bp: int = 0) -> Node:
        with self._nest():
            return self._parse_expr_inner(min_bp)

    def _parse_expr_inner(self, min_bp: int) -> Node:
        # Prefix operators.
        if self._at("-") or self._at("!") or self._at_keyword("not"):
            tok = self._advance()
            op = "-" if tok.type == "-" else "!"
            operand = self._parse_expr(_UNARY_BP)
            left: Node = Unary(op, operand)
            left.span = tok.span.merge(self._node_span(operand, tok.span))
        elif self._at_keyword("await"):
            tok = self._advance()
            operand = self._parse_expr(_AWAIT_BP)
            left = Await(operand)
            left.span = tok.span.merge(self._node_span(operand, tok.span))
        else:
            left = self._parse_postfix()

        while True:
            # Assignment (right-associative).
            if self._cur.type in _ASSIGN_OPS and min_bp < _ASSIGN_BP:
                op_tok = self._advance()
                if not isinstance(left, (Name, Member, Index)):
                    raise self._fail(
                        "SS2003",
                        "invalid assignment target",
                        op_tok,
                        "assign to a variable, a member (obj.field) or an index (obj[key])",
                    )
                value = self._parse_expr(_ASSIGN_BP - 1)
                node: Node = Assign(left, value, op_tok.type)
                node.span = self._node_span(left, op_tok.span).merge(
                    self._node_span(value, op_tok.span)
                )
                left = node
                continue
            # Ternary.
            if self._at("?") and min_bp < _TERNARY_BP:
                q_tok = self._advance()
                then_expr = self._parse_expr(0)
                self._expect(":", "':' in the ternary expression")
                else_expr = self._parse_expr(_TERNARY_BP - 1)
                node = Ternary(left, then_expr, else_expr)
                node.span = self._node_span(left, q_tok.span).merge(
                    self._node_span(else_expr, q_tok.span)
                )
                left = node
                continue
            # Binary operators, incl. `is not` / `not in` desugaring.
            op_info = self._binary_op_info()
            if op_info is None:
                break
            op, left_bp, right_bp, negated = op_info
            if left_bp <= min_bp:
                break
            self._advance()  # operator (first token for is-not / not-in)
            if negated:
                self._advance()  # second keyword
            right = self._parse_expr(right_bp)
            binary = Binary(op, left, right)
            binary.span = self._node_span(left, right.span or self._prev_span()).merge(
                self._node_span(right, self._prev_span())
            )
            if negated:
                wrapped = Unary("!", binary)
                wrapped.span = binary.span
                left = wrapped
            else:
                left = binary
        return left

    def _binary_op_info(self) -> tuple[str, int, int, bool] | None:
        tok = self._cur
        if tok.type == "KEYWORD":
            if tok.value == "is" and self._peek_keyword(1, "not"):
                op, left_bp, right_bp = _BINARY_OPS["is"]
                return op, left_bp, right_bp, True
            if tok.value == "not" and self._peek_keyword(1, "in"):
                op, left_bp, right_bp = _BINARY_OPS["in"]
                return op, left_bp, right_bp, True
            info = _BINARY_OPS.get(str(tok.value))
        else:
            info = _BINARY_OPS.get(tok.type)
        if info is None:
            return None
        return info[0], info[1], info[2], False

    def _parse_postfix(self) -> Node:
        node = self._parse_primary()
        while True:
            if self._at("("):
                args, kwargs = self._parse_call_args()
                call = Call(node, args, kwargs)
                call.span = self._node_span(node, self._prev_span()).merge(self._prev_span())
                node = call
            elif self._at(".") or self._at("?."):
                optional = self._at("?.")
                self._advance()
                name = self._parse_name_token(
                    "a member name after '?.'" if optional else "a member name after '.'"
                )
                member = Member(node, name, optional)
                member.span = self._node_span(node, self._prev_span()).merge(self._prev_span())
                node = member
            elif self._at("["):
                self._advance()
                saved = self._no_bare_lambda
                self._no_bare_lambda = 0
                try:
                    index = self._parse_expr()
                finally:
                    self._no_bare_lambda = saved
                self._expect("]", "']' after the index")
                index_node = Index(node, index)
                index_node.span = self._node_span(node, self._prev_span()).merge(self._prev_span())
                node = index_node
            else:
                return node

    def _parse_call_args(self) -> tuple[list[Node], list[tuple[str, Node]]]:
        self._expect("(")
        args: list[Node] = []
        kwargs: list[tuple[str, Node]] = []
        saved = self._no_bare_lambda
        self._no_bare_lambda = 0
        try:
            while not self._at(")"):
                if self._at("EOF"):
                    raise self._fail(
                        "SS2001",
                        "expected ')' but found end of file",
                        hint="check for a missing closing bracket",
                    )
                if self._cur.type in ("IDENT", "KEYWORD") and self._peek().type in (
                    "=",
                    ":",
                ):
                    key = str(self._advance().value)
                    self._advance()  # = or :
                    kwargs.append((key, self._parse_expr()))
                else:
                    args.append(self._parse_expr())
                if not self._match(","):
                    break
        finally:
            self._no_bare_lambda = saved
        self._expect(")", "')' after the arguments")
        return args, kwargs

    def _parse_primary(self) -> Node:
        tok = self._cur
        if tok.type == "INT":
            self._advance()
            return Literal(tok.value, "int", span=tok.span)
        if tok.type == "FLOAT":
            self._advance()
            return Literal(tok.value, "float", span=tok.span)
        if tok.type == "STRING":
            self._advance()
            return self._string_node(tok)
        if tok.type == "IDENT":
            if self._peek().type == "=>" and self._no_bare_lambda == 0:
                param = Param(str(tok.value), span=tok.span)
                self._advance()  # name
                return self._parse_lambda_body([param], tok.span, is_async=False)
            self._advance()
            return Name(str(tok.value), span=tok.span)
        if tok.type == "KEYWORD":
            return self._parse_keyword_primary(tok)
        if tok.type == "(":
            return self._parse_paren_or_lambda()
        if tok.type == "[":
            return self._parse_list_literal()
        if tok.type == "{":
            return self._parse_dict_literal()
        raise self._fail(
            "SS2004",
            f"expected an expression but found {tok.describe()}",
            tok,
            "expressions start with a value, a name, '(' , '[' or '{'",
        )

    def _parse_keyword_primary(self, tok: Token) -> Node:
        word = tok.value
        if word == "true":
            self._advance()
            return Literal(True, "bool", span=tok.span)
        if word == "false":
            self._advance()
            return Literal(False, "bool", span=tok.span)
        if word == "null":
            self._advance()
            return Literal(None, "null", span=tok.span)
        if word in ("this", "super"):
            self._advance()
            return Name(str(word), span=tok.span)
        if word == "fn":
            self._advance()
            params = self._parse_params()
            return self._parse_lambda_body(params, tok.span, is_async=False)
        if word == "async":
            return self._parse_async_lambda()
        if word == "new":
            return self._parse_new()
        if word == "match":
            return self._parse_match()
        raise self._fail(
            "SS2004",
            f"expected an expression but found the keyword '{word}'",
            tok,
        )

    def _parse_async_lambda(self) -> Node:
        start = self._expect_keyword("async").span
        if self._at_keyword("fn"):
            self._advance()
            params = self._parse_params()
            return self._parse_lambda_body(params, start, is_async=True)
        if self._at("(") and self._paren_lambda_ahead():
            params = self._parse_params()
            return self._parse_lambda_body(params, start, is_async=True)
        if self._at("IDENT") and self._peek().type == "=>":
            param_tok = self._advance()
            param = Param(str(param_tok.value), span=param_tok.span)
            return self._parse_lambda_body([param], start, is_async=True)
        raise self._fail(
            "SS2004",
            "expected 'fn', '(' or a parameter name after 'async' in an expression",
            hint="async functions are declared with 'async function name(...) { ... }'",
        )

    def _parse_lambda_body(self, params: list[Param], start: Span, is_async: bool) -> Lambda:
        self._expect("=>", "'=>' before the lambda body")
        saved = self._no_bare_lambda
        self._no_bare_lambda = 0
        try:
            if self._at("{"):
                body: Node = self._parse_block()
            else:
                body = self._parse_expr()
        finally:
            self._no_bare_lambda = saved
        node = Lambda(params, body, is_async)
        node.span = start.merge(self._node_span(body, start))
        return node

    def _paren_lambda_ahead(self) -> bool:
        """True when the '(' at the cursor closes with a following '=>'."""
        depth = 0
        idx = self._pos
        while idx < len(self.tokens):
            token_type = self.tokens[idx].type
            if token_type == "(":
                depth += 1
            elif token_type == ")":
                depth -= 1
                if depth == 0:
                    nxt = idx + 1
                    return nxt < len(self.tokens) and self.tokens[nxt].type == "=>"
            elif token_type == "EOF":
                return False
            idx += 1
        return False

    def _parse_paren_or_lambda(self) -> Node:
        start = self._cur.span
        if self._paren_lambda_ahead():
            params = self._parse_params()
            return self._parse_lambda_body(params, start, is_async=False)
        self._advance()  # (
        if self._match(")"):
            return Literal(None, "null", span=self._span_from(start))
        saved = self._no_bare_lambda
        self._no_bare_lambda = 0
        try:
            expr = self._parse_expr()
        finally:
            self._no_bare_lambda = saved
        self._expect(")", "')' after the parenthesized expression")
        if expr.span is not None:
            expr.span = start.merge(self._prev_span())
        return expr

    def _parse_list_literal(self) -> ListLit:
        start = self._expect("[").span
        elements: list[Node] = []
        saved = self._no_bare_lambda
        self._no_bare_lambda = 0
        try:
            while not self._at("]"):
                if self._at("EOF"):
                    raise self._fail(
                        "SS2001",
                        "expected ']' but found end of file",
                        hint="check for a missing closing bracket",
                    )
                elements.append(self._parse_expr())
                if not self._match(","):
                    break
        finally:
            self._no_bare_lambda = saved
        self._expect("]", "']' after the list elements")
        node = ListLit(elements)
        node.span = self._span_from(start)
        return node

    def _parse_dict_literal(self) -> DictLit:
        start = self._expect("{").span
        pairs: list[tuple[Node, Node]] = []
        saved = self._no_bare_lambda
        self._no_bare_lambda = 0
        try:
            while not self._at("}"):
                if self._at("EOF"):
                    raise self._fail(
                        "SS2001",
                        "expected '}' but found end of file",
                        hint="check for a missing closing brace",
                    )
                if self._cur.type in ("IDENT", "KEYWORD") and self._peek().type == ":":
                    key_tok = self._advance()
                    self._advance()  # :
                    key: Node = Literal(str(key_tok.value), "string", span=key_tok.span)
                    pairs.append((key, self._parse_expr()))
                elif self._at("IDENT") and self._peek().type in (",", "}"):
                    # Shorthand: {users} means {"users": users}.
                    key_tok = self._advance()
                    key = Literal(str(key_tok.value), "string", span=key_tok.span)
                    pairs.append((key, Name(str(key_tok.value), span=key_tok.span)))
                else:
                    key = self._parse_expr()
                    self._expect(":", "':' between the dict key and value")
                    pairs.append((key, self._parse_expr()))
                if not self._match(","):
                    break
        finally:
            self._no_bare_lambda = saved
        self._expect("}", "'}' after the dict entries")
        node = DictLit(pairs)
        node.span = self._span_from(start)
        return node

    def _parse_new(self) -> Call:
        start = self._expect_keyword("new").span
        name = self._parse_dotted_name("a class name after 'new'")
        target = self._name_chain(name, start)
        if self._at("("):
            args, kwargs = self._parse_call_args()
        else:
            args, kwargs = [], []
        node = Call(target, args, kwargs)
        node.span = self._span_from(start)
        return node

    def _string_node(self, tok: Token) -> Node:
        if isinstance(tok.value, str):
            return Literal(tok.value, "string", span=tok.span)
        parts: list[object] = []
        for part in tok.value:
            if isinstance(part, str):
                parts.append(part)
            else:
                # ("expr", source_text, span) from the lexer: re-lex and
                # parse the sub-expression with spans offset into the
                # original file.
                _, text, span = part
                parts.append(self._parse_interpolation(text, span))
        node = InterpolatedString(parts)  # type: ignore[arg-type]
        node.span = tok.span
        return node

    def _parse_interpolation(self, text: str, span: Span) -> Node:
        lexer = Lexer(
            text,
            self.filename,
            line_offset=span.line - 1,
            col_offset=span.col - 1,
        )
        tokens = lexer.tokenize()
        for diagnostic in lexer.diagnostics:
            self._record(diagnostic)
        sub = Parser(tokens, self.filename)
        try:
            expr = sub.parse_expression_only()
        except _ParseError as err:
            self._record(err.diagnostic)
            return Name("_error", span=span)
        for diagnostic in sub.diagnostics:
            self._record(diagnostic)
        return expr

    # -- match -------------------------------------------------------------------------

    def _parse_match(self) -> Match:
        start = self._expect_keyword("match").span
        subject = self._parse_expr()
        self._expect("{", "'{' to open the match arms")
        arms: list[MatchArm] = []
        while not self._at("}") and not self._at("EOF"):
            if self._match(",") or self._match(";"):
                continue
            if len(self.diagnostics) >= MAX_DIAGNOSTICS:
                break
            before = self._pos
            try:
                arms.append(self._parse_match_arm())
            except _ParseError as err:
                self._record(err.diagnostic)
                self._synchronize()
                if self._pos == before and not self._at("EOF") and not self._at("}"):
                    self._advance()
            self._match(",")
            self._match(";")
        self._expect("}", "'}' to close the match expression")
        node = Match(subject, arms)
        node.span = self._span_from(start)
        return node

    def _parse_match_arm(self) -> MatchArm:
        start = self._cur.span
        pattern = self._parse_pattern()
        guard: Node | None = None
        if self._match_keyword("if"):
            self._no_bare_lambda += 1
            try:
                guard = self._parse_expr()
            finally:
                self._no_bare_lambda -= 1
        self._expect("=>", "'=>' before the match arm body")
        if self._at("{"):
            body: Node = self._parse_block()
        else:
            body = self._parse_expr()
        node = MatchArm(pattern, guard, body)
        node.span = self._span_from(start)
        return node

    def _parse_pattern(self) -> Node:
        first = self._parse_single_pattern()
        if not self._at("|"):
            return first
        alternatives = [first]
        start = self._node_span(first, self._cur.span)
        while self._match("|"):
            alternatives.append(self._parse_single_pattern())
        node = OrPattern(alternatives)
        node.span = self._span_from(start)
        return node

    def _parse_single_pattern(self) -> Node:
        tok = self._cur
        if tok.type in ("INT", "FLOAT"):
            self._advance()
            kind = "int" if tok.type == "INT" else "float"
            return LiteralPattern(tok.value, kind, span=tok.span)
        if tok.type == "-":
            self._advance()
            number = self._cur
            if number.type in ("INT", "FLOAT"):
                self._advance()
                kind = "int" if number.type == "INT" else "float"
                return LiteralPattern(-number.value, kind, span=tok.span.merge(number.span))
            raise self._fail(
                "SS2008",
                "expected a number after '-' in a pattern",
                number,
            )
        if tok.type == "STRING":
            self._advance()
            if not isinstance(tok.value, str):
                raise self._fail(
                    "SS2008",
                    "interpolated strings cannot be used as patterns",
                    tok,
                    "match against a plain string literal instead",
                )
            return LiteralPattern(tok.value, "string", span=tok.span)
        if tok.type == "KEYWORD" and tok.value in ("true", "false", "null"):
            self._advance()
            value = {"true": True, "false": False, "null": None}[str(tok.value)]
            kind = "null" if tok.value == "null" else "bool"
            return LiteralPattern(value, kind, span=tok.span)
        if tok.type == "IDENT":
            name = self._parse_dotted_name("a pattern name")
            node = NamePattern(name)
            node.span = self._span_from(tok.span)
            return node
        if tok.type == "[":
            self._advance()
            elements: list[Node] = []
            while not self._at("]"):
                if self._at("EOF"):
                    raise self._fail(
                        "SS2001",
                        "expected ']' but found end of file",
                        hint="check for a missing closing bracket",
                    )
                elements.append(self._parse_pattern())
                if not self._match(","):
                    break
            self._expect("]", "']' after the list pattern")
            list_node = ListPattern(elements)
            list_node.span = self._span_from(tok.span)
            return list_node
        if tok.type == "(":
            self._advance()
            inner = self._parse_pattern()
            self._expect(")", "')' after the pattern")
            return inner
        raise self._fail(
            "SS2008",
            f"expected a pattern but found {tok.describe()}",
            tok,
            "patterns are literals, names, '_' , [list, patterns] or a | b",
        )


def parse(source: str, filename: str = "<spanstack>") -> Program:
    """Lex and parse ``source`` into a :class:`Program`.

    Raises :class:`SpanstackSyntaxError` carrying every collected diagnostic
    (lexer and parser, in source order, capped at ``MAX_DIAGNOSTICS``)
    when the source has errors.  Warnings alone do not raise.
    """
    lexer = Lexer(source, filename)
    tokens = lexer.tokenize()
    parser = Parser(tokens, filename, source)
    program = parser.parse_program()
    diagnostics = lexer.diagnostics + parser.diagnostics
    diagnostics.sort(
        key=lambda d: (
            d.span.line if d.span is not None else 0,
            d.span.col if d.span is not None else 0,
        )
    )
    diagnostics = diagnostics[:MAX_DIAGNOSTICS]
    if any(d.severity == "error" for d in diagnostics):
        raise SpanstackSyntaxError(diagnostics, source)
    return program
