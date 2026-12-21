"""Lexer for the Spanstack language.

``Lexer(source, filename).tokenize()`` returns the token list (always
terminated by an ``EOF`` token) and collects problems in
``Lexer.diagnostics`` instead of raising, so the parser can still run and
report every error in one pass.  The module-level :func:`tokenize` is the
strict variant: it raises :class:`SpanstackSyntaxError` if any diagnostic was
produced.

Token types
-----------
``INT`` (value ``int``), ``FLOAT`` (value ``float``), ``STRING``,
``IDENT`` (value the identifier text), ``KEYWORD`` (value the keyword),
``EOF`` (value ``None``), and one token type per symbol where the type is
the symbol itself: ``+ - * / // % ** == != < <= > >= && || ! = += -= *=
/= %= -> => ?. ?? .. ... . , : ; ? ( ) { } [ ] @ |``.

Strings
-------
Single-quoted strings are plain text (escapes processed, no
interpolation).  Double-quoted strings support ``{expr}`` interpolation:
the token value is then a list of parts, each either a literal ``str``
chunk or a tuple ``("expr", source_text, span)`` holding the raw source of
the interpolated expression, which the parser re-lexes and parses.  A
double-quoted string without interpolation has a plain ``str`` value, so
``isinstance(token.value, list)`` is the interpolation test.  Escapes:
``\\n \\t \\r \\\\ \\' \\" \\{ \\} \\0 \\uXXXX \\u{XXXXXX}``; anything else
is diagnostic ``SS1003`` (the character is kept literally and lexing
continues).  Both quote styles may span multiple lines.

Numbers
-------
Decimal integers/floats with ``_`` separators, exponents (``1e3``,
``1.5e-2``), and ``0x``/``0b``/``0o`` integer literals.  ``1..10`` lexes
as ``INT(1) .. INT(10)`` (a ``.`` only starts a fraction when a digit
follows it).

Comments and the ``//`` ambiguity
----------------------------------
``#`` line comments and ``/* ... */`` block comments (non-nesting) are
always comments.  ``//`` is both a line comment and floor division, so it
is disambiguated by context: after a token that can end an expression
(identifier, literal, ``)``, ``]``, ``}``, ``true``/``false``/``null``/
``this``/``super``) *and* followed by text that looks like an operand
expression, ``//`` is the floor-division operator; otherwise it starts a
comment.  In practice: ``7 // 2``, ``a // b`` and ``a // b.c`` divide,
while ``// note``, ``x = 1 // set x to one`` (prose after ``//``) comment.
A one-word trailing comment after a value (``x = 1 // done``) reads as
division by ``done`` -- use ``#`` or ``/* */`` for trailing comments.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from spanstack_language.diagnostics import Diagnostic, Span, SpanstackSyntaxError

__all__ = [
    "KEYWORDS",
    "Lexer",
    "Token",
    "tokenize",
]

KEYWORDS: frozenset[str] = frozenset(
    {
        "module",
        "import",
        "from",
        "as",
        "class",
        "interface",
        "enum",
        "struct",
        "trait",
        "extends",
        "implements",
        "function",
        "async",
        "return",
        "if",
        "else",
        "while",
        "for",
        "in",
        "break",
        "continue",
        "try",
        "catch",
        "finally",
        "throw",
        "let",
        "var",
        "const",
        "true",
        "false",
        "null",
        "this",
        "super",
        "match",
        "new",
        "public",
        "private",
        "static",
        "await",
        "is",
        "not",
        "and",
        "or",
        "fn",
    }
)

# Longest first so e.g. "..." wins over ".." and "?." over "?".
_SYMBOLS: tuple[str, ...] = (
    "...",
    "**",
    "//",
    "==",
    "!=",
    "<=",
    ">=",
    "&&",
    "||",
    "+=",
    "-=",
    "*=",
    "/=",
    "%=",
    "->",
    "=>",
    "?.",
    "??",
    "..",
    "+",
    "-",
    "*",
    "/",
    "%",
    "<",
    ">",
    "!",
    "=",
    ".",
    ",",
    ":",
    ";",
    "?",
    "(",
    ")",
    "{",
    "}",
    "[",
    "]",
    "@",
    "|",
)

_ESCAPES: dict[str, str] = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "\\": "\\",
    "'": "'",
    '"': '"',
    "{": "{",
    "}": "}",
    "0": "\0",
}

# Keyword values after which `//` can be floor division.
_VALUE_KEYWORDS = frozenset({"true", "false", "null", "this", "super"})
_VALUE_TOKEN_TYPES = frozenset({"INT", "FLOAT", "STRING", "IDENT", ")", "]", "}"})

# Does the rest of this line look like an operand expression (for the `//`
# disambiguation)?  Prose comments contain juxtaposed words / colons etc.
_OPERAND_START = re.compile(r"\s*([0-9]|\"|'|\(|\[|-|!|not\b|await\b|new\b|match\b|fn\b)")
_IDENT_START = re.compile(r"\s*([^\W\d_]\w*)", re.UNICODE)


@dataclass
class Token:
    """One lexical token.  ``type`` is ``INT``/``FLOAT``/``STRING``/
    ``IDENT``/``KEYWORD``/``EOF`` or the literal symbol text."""

    type: str
    value: Any
    span: Span

    def describe(self) -> str:
        """Short human-readable form for error messages, e.g. ``';'``."""
        if self.type == "EOF":
            return "end of file"
        if self.type == "STRING":
            return "a string literal"
        if self.type in ("INT", "FLOAT"):
            return f"number {self.value!r}"
        return f"'{self.value}'"


class Lexer:
    """Tokenizes Spanstack source, collecting diagnostics instead of raising.

    ``line_offset``/``col_offset`` shift reported spans; the parser uses
    them when re-lexing string-interpolation expressions so their spans
    point into the original file.  ``col_offset`` applies only to the
    first line.
    """

    def __init__(
        self,
        source: str,
        filename: str = "<spanstack>",
        *,
        line_offset: int = 0,
        col_offset: int = 0,
    ) -> None:
        self.source = source
        self.filename = filename
        self.diagnostics: list[Diagnostic] = []
        self._pos = 0
        self._line = 1 + line_offset
        self._col = 1 + col_offset
        self._first_line = self._line
        self._col_offset = col_offset
        self._prev: Token | None = None

    # -- low-level cursor ---------------------------------------------------

    def _peek(self, ahead: int = 0) -> str:
        idx = self._pos + ahead
        return self.source[idx] if idx < len(self.source) else ""

    def _advance(self, count: int = 1) -> str:
        text = ""
        for _ in range(count):
            if self._pos >= len(self.source):
                break
            ch = self.source[self._pos]
            text += ch
            self._pos += 1
            if ch == "\n":
                self._line += 1
                self._col = 1
            else:
                self._col += 1
        return text

    def _here(self) -> tuple[int, int]:
        return self._line, self._col

    def _span(self, start: tuple[int, int]) -> Span:
        return Span(self.filename, start[0], start[1], self._line, self._col)

    def _error(
        self,
        code: str,
        message: str,
        span: Span,
        hint: str | None = None,
    ) -> None:
        self.diagnostics.append(Diagnostic("error", code, message, span, hint))

    # -- main loop ------------------------------------------------------------

    def tokenize(self) -> list[Token]:
        tokens: list[Token] = []
        while True:
            self._skip_space_and_comments()
            start = self._here()
            ch = self._peek()
            if not ch:
                tokens.append(Token("EOF", None, self._span(start)))
                return tokens
            token = self._next_token(start, ch)
            if token is not None:
                tokens.append(token)
                self._prev = token

    def _next_token(self, start: tuple[int, int], ch: str) -> Token | None:
        if ch.isalpha() or ch == "_":
            return self._lex_word(start)
        if ch.isdigit():
            return self._lex_number(start)
        if ch in ("'", '"'):
            return self._lex_string(start, ch)
        for symbol in _SYMBOLS:
            if self.source.startswith(symbol, self._pos):
                # `//` reaching here is floor division: comments were
                # consumed by _skip_space_and_comments.
                self._advance(len(symbol))
                return Token(symbol, symbol, self._span(start))
        self._advance()
        hint = None
        if ch == "&":
            hint = "did you mean '&&'?"
        elif ch == "$":
            hint = "string interpolation is written {expr}, without a $"
        elif ch == "`":
            hint = "strings use single or double quotes"
        self._error("SS1004", f"unexpected character {ch!r}", self._span(start), hint)
        return None

    # -- whitespace / comments ------------------------------------------------

    def _skip_space_and_comments(self) -> None:
        while True:
            ch = self._peek()
            if ch and ch.isspace():
                self._advance()
                continue
            if ch == "#":
                self._skip_line_comment()
                continue
            if self.source.startswith("/*", self._pos):
                self._skip_block_comment()
                continue
            if self.source.startswith("//", self._pos) and not self._is_floor_division():
                self._skip_line_comment()
                continue
            return

    def _skip_line_comment(self) -> None:
        while self._peek() and self._peek() != "\n":
            self._advance()

    def _skip_block_comment(self) -> None:
        start = self._here()
        self._advance(2)
        while True:
            if not self._peek():
                self._error(
                    "SS1002",
                    "unterminated block comment",
                    self._span(start),
                    "add a closing '*/'",
                )
                return
            if self.source.startswith("*/", self._pos):
                self._advance(2)
                return
            self._advance()

    def _is_floor_division(self) -> bool:
        """Decide whether the ``//`` at the cursor divides or comments.

        See the module docstring for the rule.
        """
        prev = self._prev
        if prev is None:
            return False
        if prev.type == "KEYWORD":
            if prev.value not in _VALUE_KEYWORDS:
                return False
        elif prev.type not in _VALUE_TOKEN_TYPES:
            return False
        rest = self.source[self._pos + 2 :]
        line_end = rest.find("\n")
        if line_end != -1:
            rest = rest[:line_end]
        if not rest.strip():
            return False
        if _OPERAND_START.match(rest):
            # A number/string/paren operand, unless prose follows it
            # (e.g. `// 2 things to fix` after a value is a comment).
            return not self._looks_like_prose(rest)
        match = _IDENT_START.match(rest)
        if match:
            word = match.group(1)
            if word in KEYWORDS and word not in _VALUE_KEYWORDS:
                return False
            return not self._looks_like_prose(rest)
        return False

    @staticmethod
    def _looks_like_prose(rest: str) -> bool:
        """Heuristic: juxtaposed bare words / a colon mean comment prose,
        not an expression (``set x to one``, ``TODO: fix``)."""
        # Strip string literals so their contents cannot look like prose.
        scrubbed = re.sub(r"\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'", "0", rest)
        if ":" in scrubbed and "?" not in scrubbed:
            # A colon outside a ternary / dict is prose punctuation.
            # Dict colons sit inside braces; check brace depth crudely.
            depth = 0
            for ch in scrubbed:
                if ch in "([{":
                    depth += 1
                elif ch in ")]}":
                    depth = max(depth - 1, 0)
                elif ch == ":" and depth == 0:
                    return True
        tokens = re.findall(r"[^\W\d_]\w*|\d[\w.]*|[^\s\w]", scrubbed, re.UNICODE)
        # Two adjacent value-ish tokens with no operator between them
        # cannot be one expression.
        value_like = [
            bool(re.fullmatch(r"[^\W\d_]\w*|\d[\w.]*", tok, re.UNICODE)) for tok in tokens
        ]
        for i in range(len(tokens) - 1):
            if value_like[i] and value_like[i + 1]:
                # `a in b`, `a is b`, `a and b` are expressions.
                if tokens[i] in KEYWORDS or tokens[i + 1] in KEYWORDS:
                    continue
                return True
        return False

    # -- words ------------------------------------------------------------------

    def _lex_word(self, start: tuple[int, int]) -> Token:
        begin = self._pos
        while True:
            ch = self._peek()
            if ch and (ch.isalnum() or ch == "_"):
                self._advance()
            else:
                break
        text = self.source[begin : self._pos]
        kind = "KEYWORD" if text in KEYWORDS else "IDENT"
        return Token(kind, text, self._span(start))

    # -- numbers ------------------------------------------------------------------

    def _lex_number(self, start: tuple[int, int]) -> Token:
        begin = self._pos
        if self._peek() == "0" and self._peek(1) and self._peek(1) in "xXbBoO":
            kind = self._peek(1).lower()
            digits = {"x": "0123456789abcdefABCDEF", "b": "01", "o": "01234567"}[kind]
            self._advance(2)
            digit_start = self._pos
            while self._peek() and (self._peek() in digits or self._peek() == "_"):
                self._advance()
            text = self.source[begin : self._pos]
            if self._pos == digit_start:
                kind_name = {"x": "hexadecimal", "b": "binary", "o": "octal"}[kind]
                self._error(
                    "SS1005",
                    f"invalid number literal '{text}'",
                    self._span(start),
                    f"expected {kind_name} digits after '0{kind}'",
                )
                return Token("INT", 0, self._span(start))
            self._check_number_tail(start)
            base = {"x": 16, "b": 2, "o": 8}[kind]
            return Token("INT", int(text.replace("_", ""), base), self._span(start))

        while self._peek().isdigit() or self._peek() == "_":
            self._advance()
        is_float = False
        # Fraction: '.' only when a digit follows, so `1..10` stays a range
        # and `1.method()` stays a member access.
        if self._peek() == "." and self._peek(1).isdigit():
            is_float = True
            self._advance()
            while self._peek().isdigit() or self._peek() == "_":
                self._advance()
        if self._peek() and self._peek() in "eE":
            ahead = 1
            if self._peek(ahead) and self._peek(ahead) in "+-":
                ahead += 1
            if self._peek(ahead).isdigit():
                is_float = True
                self._advance(ahead)
                while self._peek().isdigit() or self._peek() == "_":
                    self._advance()
        text = self.source[begin : self._pos]
        self._check_number_tail(start)
        cleaned = text.replace("_", "")
        if is_float:
            return Token("FLOAT", float(cleaned), self._span(start))
        return Token("INT", int(cleaned), self._span(start))

    def _check_number_tail(self, start: tuple[int, int]) -> None:
        ch = self._peek()
        if ch and (ch.isalpha() or ch == "_"):
            begin = self._pos
            while self._peek() and (self._peek().isalnum() or self._peek() == "_"):
                self._advance()
            tail = self.source[begin : self._pos]
            self._error(
                "SS1005",
                f"invalid number literal: '{tail}' directly follows a number",
                self._span(start),
                "add a space or an operator between the number and the name",
            )

    # -- strings ------------------------------------------------------------------

    def _lex_string(self, start: tuple[int, int], quote: str) -> Token:
        self._advance()  # opening quote
        parts: list[Any] = []
        chunk: list[str] = []
        interpolated = False
        while True:
            ch = self._peek()
            if not ch:
                self._error(
                    "SS1001",
                    "unterminated string literal",
                    self._span(start),
                    f"add a closing {quote} quote",
                )
                break
            if ch == quote:
                self._advance()
                break
            if ch == "\\":
                chunk.append(self._lex_escape(start))
                continue
            if quote == '"' and ch == "{":
                expr_part = self._lex_interpolation(start)
                if expr_part is not None:
                    interpolated = True
                    if chunk:
                        parts.append("".join(chunk))
                        chunk = []
                    parts.append(expr_part)
                continue
            chunk.append(self._advance())
        if not interpolated:
            return Token("STRING", "".join(chunk), self._span(start))
        if chunk:
            parts.append("".join(chunk))
        return Token("STRING", parts, self._span(start))

    def _lex_escape(self, string_start: tuple[int, int]) -> str:
        escape_start = self._here()
        self._advance()  # backslash
        ch = self._peek()
        if not ch:
            self._error(
                "SS1001",
                "unterminated string literal",
                self._span(string_start),
                "the string ends with a lone backslash",
            )
            return ""
        if ch in _ESCAPES:
            self._advance()
            return _ESCAPES[ch]
        if ch == "u":
            return self._lex_unicode_escape(escape_start)
        if ch == "\n":
            # Line continuation inside a string.
            self._advance()
            return ""
        self._advance()
        self._error(
            "SS1003",
            f"invalid escape sequence '\\{ch}'",
            self._span(escape_start),
            "valid escapes are \\n \\t \\r \\\\ \\' \\\" \\{ \\} \\0 and \\uXXXX",
        )
        return ch

    def _lex_unicode_escape(self, escape_start: tuple[int, int]) -> str:
        self._advance()  # 'u'
        if self._peek() == "{":
            self._advance()
            begin = self._pos
            while self._peek() and self._peek() != "}":
                self._advance()
            digits = self.source[begin : self._pos]
            if self._peek() == "}":
                self._advance()
            else:
                self._error(
                    "SS1007",
                    "unterminated unicode escape",
                    self._span(escape_start),
                    "write \\u{1F600} with a closing '}'",
                )
                return ""
        else:
            digits = ""
            for _ in range(4):
                if self._peek() and self._peek() in "0123456789abcdefABCDEF":
                    digits += self._advance()
                else:
                    break
            if len(digits) != 4:
                self._error(
                    "SS1007",
                    "invalid unicode escape",
                    self._span(escape_start),
                    "write \\uXXXX with exactly four hexadecimal digits, or \\u{...}",
                )
                return ""
        try:
            code_point = int(digits, 16)
            return chr(code_point)
        except (ValueError, OverflowError):
            self._error(
                "SS1007",
                f"invalid unicode code point '{digits}'",
                self._span(escape_start),
                "code points range from 0 to 10FFFF",
            )
            return ""

    def _lex_interpolation(self, string_start: tuple[int, int]) -> tuple[str, str, Span] | None:
        """Lex ``{expr}`` inside a double-quoted string.

        Returns ``("expr", source_text, span)`` where ``span`` covers the
        expression source (not the braces), or ``None`` after recording a
        diagnostic for an empty/unterminated interpolation.
        """
        brace_start = self._here()
        self._advance()  # '{'
        expr_start = self._here()
        begin = self._pos
        depth = 1
        while True:
            ch = self._peek()
            if not ch:
                self._error(
                    "SS1006",
                    "unterminated string interpolation",
                    self._span(brace_start),
                    "add a closing '}' for the interpolated expression",
                )
                self._error(
                    "SS1001",
                    "unterminated string literal",
                    self._span(string_start),
                    'add a closing " quote',
                )
                return None
            if ch in ("'", '"'):
                self._skip_nested_string(ch)
                continue
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    text = self.source[begin : self._pos]
                    expr_span = Span(
                        self.filename,
                        expr_start[0],
                        expr_start[1],
                        self._line,
                        self._col,
                    )
                    self._advance()  # '}'
                    if not text.strip():
                        self._error(
                            "SS1006",
                            "empty string interpolation",
                            self._span(brace_start),
                            'write an expression inside the braces, e.g. "{name}"',
                        )
                        return None
                    return ("expr", text, expr_span)
            self._advance()

    def _skip_nested_string(self, quote: str) -> None:
        """Skip a string literal inside an interpolation expression,
        honouring escapes and (for double quotes) nested interpolation."""
        self._advance()  # opening quote
        while True:
            ch = self._peek()
            if not ch:
                return
            if ch == "\\":
                self._advance()
                if self._peek():
                    self._advance()
                continue
            if ch == quote:
                self._advance()
                return
            if quote == '"' and ch == "{":
                # Nested interpolation: balance its braces.
                depth = 0
                while True:
                    inner = self._peek()
                    if not inner:
                        return
                    if inner in ("'", '"'):
                        self._skip_nested_string(inner)
                        continue
                    if inner == "{":
                        depth += 1
                    elif inner == "}":
                        depth -= 1
                        self._advance()
                        if depth == 0:
                            break
                        continue
                    self._advance()
                continue
            self._advance()


def tokenize(source: str, filename: str = "<spanstack>") -> list[Token]:
    """Tokenize ``source``, raising :class:`SpanstackSyntaxError` on any
    lexer diagnostic.  Use :class:`Lexer` directly to collect diagnostics
    without raising."""
    lexer = Lexer(source, filename)
    tokens = lexer.tokenize()
    if lexer.diagnostics:
        raise SpanstackSyntaxError(lexer.diagnostics, source)
    return tokens
