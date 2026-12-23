"""Spanstack .spans tools: formatter, linter, Markdown doc generator.

Built on the spanstack-language lexer/parser.  The formatter is
token-based (comments and literal spellings preserved verbatim,
idempotent); the linter and doc generator work from the parsed AST.
"""

from spanstack_spans_tools.docgen import (
    Symbol,
    extract_symbols,
    generate_docs,
    generate_markdown,
    generate_project_docs,
)
from spanstack_spans_tools.formatter import (
    FormatError,
    format_source,
    format_spans,
    is_formatted,
)
from spanstack_spans_tools.linter import LintIssue, lint_source, lint_spans

__version__ = "0.25.0-alpha"

__all__ = [
    "FormatError",
    "LintIssue",
    "Symbol",
    "__version__",
    "extract_symbols",
    "format_source",
    "format_spans",
    "generate_docs",
    "generate_markdown",
    "generate_project_docs",
    "is_formatted",
    "lint_source",
    "lint_spans",
]
