"""Source spans and diagnostics for the Spanstack language.

Every token and AST node carries a :class:`Span`.  Lines and columns are
1-based; ``end_line``/``end_col`` point *just past* the last character of
the spanned text (exclusive end), so a one-character token at column 1 has
``col == 1`` and ``end_col == 2``.

Diagnostic codes are namespaced by phase:

* ``SS1xxx`` -- lexer errors
* ``SS2xxx`` -- parser errors
* ``SS3xxx`` and above are reserved for later phases (semantic analysis,
  type checking, ...) implemented in sibling modules.

A :class:`Diagnostic` renders against the original source text as::

    app.spans:3:14: error SS2001: expected ')' but found ';'
        return Response.json(user;
                             ^
      hint: check for a missing closing bracket

:class:`SpanstackSyntaxError` bundles every diagnostic collected while lexing
and parsing a source file (the parser recovers and keeps going, so callers
usually see all problems in one pass rather than one at a time).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

__all__ = [
    "Diagnostic",
    "SpanstackSyntaxError",
    "Span",
]


@dataclass(frozen=True)
class Span:
    """A range of source text.  Lines/columns are 1-based, end exclusive."""

    file: str
    line: int
    col: int
    end_line: int
    end_col: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "line": self.line,
            "col": self.col,
            "end_line": self.end_line,
            "end_col": self.end_col,
        }

    def merge(self, other: Span) -> Span:
        """Return the smallest span covering both ``self`` and ``other``."""
        if (other.line, other.col) < (self.line, self.col):
            start, end = other, self
        else:
            start, end = self, other
        if (end.end_line, end.end_col) < (start.end_line, start.end_col):
            end_line, end_col = start.end_line, start.end_col
        else:
            end_line, end_col = end.end_line, end.end_col
        return Span(self.file, start.line, start.col, end_line, end_col)


@dataclass
class Diagnostic:
    """One problem found while processing Spanstack source.

    ``severity`` is ``"error"`` or ``"warning"``; ``code`` is a stable
    ``NX####`` identifier; ``span`` locates the problem (``None`` when it
    has no single location); ``hint`` optionally suggests a fix.
    """

    severity: str
    code: str
    message: str
    span: Span | None
    hint: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
            "span": self.span.to_dict() if self.span is not None else None,
            "hint": self.hint,
        }

    def render(self, source: str) -> str:
        """Render this diagnostic against ``source`` in compiler style.

        Format: a ``file:line:col: severity CODE: message`` header, the
        offending source line, a caret underline, and an optional hint
        line.  Without a span (or when the span falls outside ``source``)
        only the header and hint are shown.
        """
        if self.span is None:
            header = f"{self.severity} {self.code}: {self.message}"
            lines = [header]
        else:
            span = self.span
            header = (
                f"{span.file}:{span.line}:{span.col}: {self.severity} {self.code}: {self.message}"
            )
            lines = [header]
            source_lines = source.splitlines()
            if 1 <= span.line <= len(source_lines):
                excerpt = source_lines[span.line - 1].expandtabs(4)
                lines.append(excerpt)
                # Caret position must account for tab expansion above.
                raw_prefix = source_lines[span.line - 1][: max(span.col - 1, 0)]
                caret_col = len(raw_prefix.expandtabs(4))
                if span.end_line == span.line:
                    width = max(span.end_col - span.col, 1)
                else:
                    width = max(len(excerpt) - caret_col, 1)
                lines.append(" " * caret_col + "^" * width)
        if self.hint:
            lines.append(f"  hint: {self.hint}")
        return "\n".join(lines)

    def __str__(self) -> str:
        if self.span is None:
            return f"{self.severity} {self.code}: {self.message}"
        span = self.span
        return f"{span.file}:{span.line}:{span.col}: {self.severity} {self.code}: {self.message}"


class SpanstackSyntaxError(Exception):
    """Raised when lexing/parsing produced one or more error diagnostics.

    ``diagnostics`` holds every diagnostic collected (the lexer and parser
    recover where they can, so this is normally the complete list for the
    file, capped by the parser).  ``source`` is the original text when
    known, which lets ``str(error)`` render full caret excerpts.
    """

    def __init__(self, diagnostics: list[Diagnostic], source: str | None = None) -> None:
        self.diagnostics: list[Diagnostic] = list(diagnostics)
        self.source = source
        super().__init__(self._summarize())

    def _summarize(self) -> str:
        if not self.diagnostics:
            return "syntax error"
        if self.source is not None:
            return "\n".join(d.render(self.source) for d in self.diagnostics)
        return "\n".join(str(d) for d in self.diagnostics)
