"""Formatter for ``.spans`` source.

    format_source("function main(){print( 1+2 )}\\n")
    # 'function main() {\\n    print(1 + 2)\\n}\\n'

How it works, honestly: this is a *token-based* formatter built on the
real ``spanstack_language`` lexer, not an AST pretty-printer.  Token
text is recovered verbatim from the source via token spans, so string
literals (including interpolation), number spellings (``0xFF``,
``1_000``) and comments are preserved exactly; only whitespace between
tokens is rewritten.  That makes formatting safe on code that does not
parse yet, but it also means:

- author line breaks are mostly preserved (blank lines collapse to one,
  block braces ``{ ... }`` are expanded onto their own lines, dict
  literals stay inline when written inline);
- semicolons are kept as written, never added or removed;
- two statements written on one line without a semicolon stay on one
  line (token streams cannot always tell where statements end);
- lexically invalid source (unterminated string/comment, bad character)
  raises :class:`FormatError` instead of guessing.

Formatting is idempotent: ``format_source(format_source(x)) ==
format_source(x)``.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass

from spanstack_language import is_view_source
from spanstack_language.diagnostics import Diagnostic
from spanstack_language.lexer import Lexer

__all__ = ["FormatError", "format_source", "format_spans", "is_formatted"]


class FormatError(ValueError):
    """Raised when source cannot be lexed, so formatting would be unsafe."""

    def __init__(self, diagnostics: list[Diagnostic]) -> None:
        self.diagnostics = list(diagnostics)
        super().__init__(
            "cannot format lexically invalid source: " + "; ".join(str(d) for d in self.diagnostics)
        )


_COMMENT_RE = re.compile(r"/\*.*?\*/|//[^\n]*|#[^\n]*", re.DOTALL)
_BINARY_OPS = frozenset(
    {
        "=",
        "+=",
        "-=",
        "*=",
        "/=",
        "%=",
        "==",
        "!=",
        "<",
        "<=",
        ">",
        ">=",
        "+",
        "-",
        "*",
        "/",
        "//",
        "%",
        "**",
        "&&",
        "||",
        "->",
        "=>",
        "??",
        "|",
    }
)
_BLOCK_KEYWORDS = frozenset(
    {
        "class",
        "interface",
        "enum",
        "struct",
        "trait",
        "if",
        "while",
        "for",
        "match",
        "else",
        "try",
        "catch",
        "finally",
        "function",
    }
)
_VALUE_KEYWORDS = frozenset({"true", "false", "null", "this", "super"})
_CLOSERS = frozenset({"}", ")", "]"})
_OPENERS = frozenset({"{", "(", "["})


@dataclass
class _Item:
    kind: str  # "token" | "comment"
    text: str
    type: str  # token type, or "comment"
    value: object = None
    line: int = 1
    col: int = 1
    newlines_before: int = 0
    space_before: bool = False  # whitespace (no newline) preceded it

    @property
    def is_line_comment(self) -> bool:
        return self.kind == "comment" and not self.text.startswith("/*")


def _line_starts(source: str) -> list[int]:
    starts = [0]
    for match in re.finditer("\n", source):
        starts.append(match.end())
    return starts


def _offset(starts: list[int], line: int, col: int) -> int:
    return starts[line - 1] + col - 1


def _position(starts: list[int], offset: int) -> tuple[int, int]:
    line = bisect.bisect_right(starts, offset)
    return line, offset - starts[line - 1] + 1


def _gap_items(gap: str, gap_offset: int, starts: list[int]) -> tuple[list[_Item], int, bool]:
    """Comments inside a whitespace gap, plus the whitespace facts
    (newlines / had-space) of the segment after the last comment."""
    items: list[_Item] = []
    cursor = 0
    for match in _COMMENT_RE.finditer(gap):
        before = gap[cursor : match.start()]
        line, col = _position(starts, gap_offset + match.start())
        text = "\n".join(part.rstrip() for part in match.group().split("\n"))
        items.append(
            _Item(
                kind="comment",
                text=text,
                type="comment",
                line=line,
                col=col,
                newlines_before=before.count("\n"),
                space_before=bool(before) and "\n" not in before,
            )
        )
        cursor = match.end()
    tail = gap[cursor:]
    return items, tail.count("\n"), bool(tail) and "\n" not in tail


def _lex_items(source: str, filename: str) -> list[_Item]:
    lexer = Lexer(source, filename)
    tokens = lexer.tokenize()
    if lexer.diagnostics:
        raise FormatError(lexer.diagnostics)
    starts = _line_starts(source)
    items: list[_Item] = []
    prev_end = 0
    for token in tokens:
        start = _offset(starts, token.span.line, token.span.col)
        end = _offset(starts, token.span.end_line, token.span.end_col)
        comments, newlines, space = _gap_items(source[prev_end:start], prev_end, starts)
        items.extend(comments)
        if token.type == "EOF":
            break
        items.append(
            _Item(
                kind="token",
                text=source[start:end],
                type=token.type,
                value=token.value,
                line=token.span.line,
                col=token.span.col,
                newlines_before=newlines,
                space_before=space,
            )
        )
        prev_end = end
    else:  # pragma: no cover - lexer always appends EOF
        pass
    # Trailing comments after the last token (in the EOF gap, handled
    # above because EOF is a token) are already included.
    return items


def _extract_comments(source: str, filename: str = "<spans>") -> list[_Item]:
    """Comment items with positions; shared with the linter."""
    return [item for item in _lex_items(source, filename) if item.kind == "comment"]


def _prev_token(items: list[_Item], index: int) -> _Item | None:
    for j in range(index - 1, -1, -1):
        if items[j].kind == "token":
            return items[j]
    return None


def _next_token(items: list[_Item], index: int) -> _Item | None:
    for j in range(index + 1, len(items)):
        if items[j].kind == "token":
            return items[j]
    return None


def _statement_values(items: list[_Item], index: int) -> list[object]:
    """Token values from the start of the current statement/line up to
    (not including) ``items[index]`` -- used for brace classification."""
    values: list[object] = []
    j = index - 1
    while j >= 0:
        item = items[j]
        if item.kind == "token":
            if item.type in (";", "{", "}"):
                break
            values.append(item.value)
            if item.newlines_before > 0 and j != index - 1:
                break
        j -= 1
    return values


def _brace_kind(items: list[_Item], index: int) -> str:
    """Classify a ``{`` as 'block', 'match' or 'dict' from context."""
    prev = _prev_token(items, index)
    if prev is None:
        return "block"
    if prev.type == "=>":
        # Lambda/match-arm block, unless the content is dict-shaped
        # (`=> {"a": 1}` / `=> {key: value}`) or empty.
        first_index = next(
            (j for j in range(index + 1, len(items)) if items[j].kind == "token"),
            None,
        )
        if first_index is None:
            return "dict"
        first = items[first_index]
        if first.type == "}":
            return "dict"
        if first.type in ("STRING", "IDENT"):
            after = _next_token(items, first_index)
            if after is not None and after.type == ":":
                return "dict"
        return "block"
    if prev.type in ("=", "(", "[", ",", ":", "?", "??", "..") or prev.type in _BINARY_OPS:
        return "dict"
    if prev.type == "KEYWORD" and prev.value in ("return", "throw"):
        return "dict"
    if prev.type == ")":
        return "block"
    if prev.type == "KEYWORD" and prev.value in ("else", "try", "finally"):
        return "block"
    values = _statement_values(items, index)
    if "match" in values:
        return "match"
    if any(value in _BLOCK_KEYWORDS for value in values):
        return "block"
    if prev.type == "KEYWORD":
        return "block"
    return "dict"


def _is_unary(items: list[_Item], index: int) -> bool:
    """Is the ``-``/``!``/``+`` at ``index`` a prefix operator?"""
    prev = _prev_token(items, index)
    if prev is None:
        return True
    if prev.type in ("IDENT", "INT", "FLOAT", "STRING", ")", "]", "}"):
        return False
    return not (prev.type == "KEYWORD" and prev.value in _VALUE_KEYWORDS)


def _is_optional_question(items: list[_Item], index: int) -> bool:
    """``String?`` / ``List[Int]?`` (adjacent, type-like) vs ternary ``?``."""
    item = items[index]
    prev = _prev_token(items, index)
    if prev is None or item.newlines_before > 0 or item.space_before:
        return False
    if prev.type == "]":
        return True
    return prev.type == "IDENT" and isinstance(prev.value, str) and prev.value[:1].isupper()


class _Formatter:
    def __init__(self, items: list[_Item], indent: int) -> None:
        self.items = items
        self.indent = indent
        self.lines: list[str] = []
        self.current: str | None = None
        self.depth = 0  # delimiter depth (ternary tracking)
        self.level = 0  # indent level: +1 per line that opens a level,
        # however many brackets that line opens (`table([` indents once)
        self.line_base_level = 0
        self.line_tokens: list[_Item] = []
        self.stack: list[tuple[str, str]] = []  # (opener, brace kind or "")
        self.ternary_pending: dict[int, int] = {}
        self.last_closed_brace = ""

    # -- output helpers ----------------------------------------------------
    def _start_line(self, item: _Item, index: int) -> None:
        base = self.level
        if item.type in _CLOSERS:
            base = max(base - 1, 0)
        self.line_base_level = base
        self.line_tokens = []
        display = base + (1 if self._is_continuation(item, index) else 0)
        self.current = " " * (self.indent * display)

    def _is_continuation(self, item: _Item, index: int) -> bool:
        # Extra indent for wrapped expressions, only when no paren/bracket
        # is open (inside those, the bracket level already indents).
        brace_depth = sum(1 for opener, _ in self.stack if opener == "{")
        if self.depth != brace_depth:
            return False
        if item.type in (".", "?."):
            return True
        prev = _prev_token(self.items, index)
        return prev is not None and (prev.type in _BINARY_OPS or prev.type in ("?", ":"))

    def _flush(self) -> None:
        if self.current is not None:
            self.lines.append(self.current.rstrip())
            self.current = None
            if self.line_tokens:
                net = sum(
                    1 if t.type in _OPENERS else -1 if t.type in _CLOSERS else 0
                    for t in self.line_tokens
                )
                opens_level = net > 0 or self.line_tokens[-1].type in _OPENERS
                self.level = self.line_base_level + (1 if opens_level else 0)
                self.line_tokens = []

    def _blank_line(self) -> None:
        self._flush()
        if self.lines and self.lines[-1] != "":
            self.lines.append("")

    # -- newline decisions ---------------------------------------------------
    def _wants_newline(self, item: _Item, index: int) -> bool:
        prev = self.items[index - 1] if index else None
        if prev is None:
            return False
        if prev.is_line_comment:
            return True
        prev_token = _prev_token(self.items, index)
        # `} else {` / `} catch` / `} finally` stay joined.
        if (
            prev_token is not None
            and prev_token.type == "}"
            and item.type == "KEYWORD"
            and item.value in ("else", "catch", "finally")
        ):
            return False
        # Trailing comment stays on its line.
        if item.kind == "comment" and item.newlines_before == 0:
            return False
        if prev_token is not None and prev_token.type == "{":
            kind = self.stack[-1][1] if self.stack else "block"
            if kind in ("block", "match") and item.type != "}":
                return True
        if (
            item.type == "}"
            and self.stack
            and self.stack[-1][0] == "{"
            and self.stack[-1][1] in ("block", "match")
            and (prev_token is None or prev_token.type != "{")
        ):
            return True
        if prev_token is not None and prev_token.type == ";" and item.type not in _CLOSERS:
            return True
        if (
            prev_token is not None
            and prev_token.type == "}"
            and self.last_closed_brace in ("block", "match")
            and item.kind == "token"
            and item.type not in _CLOSERS
            and item.type not in (",", ";", ".", "?.", "(", "[")
            and item.type not in _BINARY_OPS
            and not (item.type == "KEYWORD" and item.value in ("and", "or", "in", "is"))
        ):
            return True
        return item.newlines_before > 0

    # -- spacing ---------------------------------------------------------------
    def _space_before(self, item: _Item, index: int) -> str:
        prev = self.items[index - 1]
        if item.kind == "comment":
            return "  "  # trailing comment
        if prev.kind == "comment":
            return " "
        prev_token = prev  # comments handled above
        cur = item.type
        if cur in (",", ";", ")", "]", ".", "?.", "}"):
            return ""
        if cur == ":":
            return " " if self.ternary_pending.get(self.depth, 0) else ""
        if cur == "?":
            return "" if _is_optional_question(self.items, index) else " "
        if cur == "..":
            return ""
        if prev_token.type in ("(", "[", "{", ".", "?.", "@", "...", ".."):
            return ""
        if prev_token.type == ":":
            # `import python:math` keeps its colon tight.
            if prev_token is not None:
                before_colon = _prev_token(self.items, index - 1)
                if before_colon is not None and before_colon.value == "python":
                    values = _statement_values(self.items, index - 1)
                    if "import" in values or "from" in values:
                        return ""
            return " "
        if prev_token.type in (",", ";"):
            return " "
        if prev_token.type in ("-", "!", "+") and _is_unary(self.items, index - 1):
            return ""
        if cur == "(":
            if prev_token.type in ("IDENT", ")", "]", "STRING", "INT", "FLOAT"):
                return ""
            if prev_token.type == "KEYWORD" and prev_token.value in (
                "function",
                "fn",
            ):
                return ""
            return " "
        if cur == "[":
            if prev_token.type in ("IDENT", ")", "]", "STRING"):
                return ""
            return " "
        if cur == "{":
            return " "
        if cur == "...":
            return "" if prev_token.type == "IDENT" else " "
        if cur in ("-", "!") and _is_unary(self.items, index):
            return " "
        if cur in _BINARY_OPS:
            return " "
        if cur == "KEYWORD" and item.value in ("and", "or", "in", "is"):
            return " "
        return " "

    # -- main loop ---------------------------------------------------------------
    def run(self) -> str:
        for index, item in enumerate(self.items):
            if index == 0:
                self._start_line(item, index)
            elif self._wants_newline(item, index):
                if (
                    item.newlines_before >= 2
                    and item.type not in _CLOSERS
                    and self.items[index - 1].type not in _OPENERS
                    and not self.items[index - 1].is_line_comment
                ):
                    self._blank_line()
                else:
                    self._flush()
                self._start_line(item, index)
            else:
                assert self.current is not None
                self.current += self._space_before(item, index)
            assert self.current is not None
            self.current += item.text
            if item.kind == "token":
                self.line_tokens.append(item)
            self._after(item, index)
        self._flush()
        while self.lines and self.lines[-1] == "":
            self.lines.pop()
        if not self.lines:
            return ""
        return "\n".join(self.lines) + "\n"

    def _after(self, item: _Item, index: int) -> None:
        if item.kind != "token":
            return
        if item.type == "{":
            self.stack.append(("{", _brace_kind(self.items, index)))
            self.depth = len(self.stack)
        elif item.type in ("(", "["):
            self.stack.append((item.type, ""))
            self.depth = len(self.stack)
        elif item.type in _CLOSERS:
            opener = {"}": "{", ")": "(", "]": "["}[item.type]
            kind = ""
            # Pop to the matching opener (tolerates unbalanced input).
            for pos in range(len(self.stack) - 1, -1, -1):
                if self.stack[pos][0] == opener:
                    kind = self.stack[pos][1]
                    del self.stack[pos:]
                    break
            self.depth = max(len(self.stack), 0)
            if item.type == "}":
                self.last_closed_brace = kind
            return
        if item.type == "?" and not _is_optional_question(self.items, index):
            self.ternary_pending[self.depth] = self.ternary_pending.get(self.depth, 0) + 1
        elif item.type == ":" and self.ternary_pending.get(self.depth, 0):
            self.ternary_pending[self.depth] -= 1


def format_source(source: str, *, indent: int = 4, filename: str = "<spans>") -> str:
    """Format ``.spans`` source text (see module docstring for limits).

    View sources (``@view`` first line) are pages, not programs, and are
    returned unchanged.
    """
    if is_view_source(source):
        return source
    if not 1 <= indent <= 8:
        raise ValueError("indent must be between 1 and 8")
    source = source.replace("\r\n", "\n").replace("\r", "\n")
    items = _lex_items(source, filename)
    if not items:
        return ""
    return _Formatter(items, indent).run()


format_spans = format_source


def is_formatted(source: str, *, indent: int = 4) -> bool:
    """True when ``source`` is already in formatted form."""
    return format_source(source, indent=indent) == source
