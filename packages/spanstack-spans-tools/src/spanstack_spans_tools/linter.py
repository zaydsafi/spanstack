"""Linter for ``.spans`` source.

    issues = lint_source(source, filename="app.spans")
    for issue in issues:
        print(issue)   # app.spans:3:5: warning ST006: unused variable 'x'

Rules (all warnings unless noted; disable with ``disabled={"ST007"}``):

- ``ST000`` syntax error (error; from the spanstack-language parser --
  AST rules are skipped for that file, line rules still run)
- ``ST001`` trailing whitespace
- ``ST002`` line longer than ``max_line_length`` (default 100)
- ``ST003`` TODO/FIXME/XXX/HACK comment
- ``ST004`` naming: functions/variables/fields/params ``snake_case``,
  classes/interfaces/enums/structs/traits and enum variants
  ``PascalCase``, ``const`` names ``UPPER_SNAKE_CASE``
- ``ST005`` unused import
- ``ST006`` unused variable (``let``/``var``/``const`` inside a function,
  and ``for`` loop variables; ``_``-prefixed names are exempt)
- ``ST007`` missing type hints on a function (untyped params and/or no
  return type; ``init``/``main`` need no return type)
- ``ST008`` tab character used for indentation
- ``ST009`` missing final newline / more than two consecutive blank lines

Honest limits: unused checks are name-based over the whole file, not
scope-resolved -- a same-named use in another scope can mask an unused
variable, and names only referenced through strings/reflection look
unused.  Parameters are not checked for unused (interface methods and
callbacks legitimately ignore them).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from spanstack_language import ast_nodes as ast
from spanstack_language import is_view_source, parse
from spanstack_language.diagnostics import SpanstackSyntaxError

from spanstack_spans_tools.formatter import FormatError, _extract_comments

__all__ = ["LintIssue", "lint_source", "lint_spans"]

_SNAKE = re.compile(r"^_?[a-z][a-z0-9_]*$")
_PASCAL = re.compile(r"^_?[A-Z][A-Za-z0-9]*$")
_UPPER_SNAKE = re.compile(r"^_?[A-Z][A-Z0-9_]*$")
_TODO = re.compile(r"\b(TODO|FIXME|XXX|HACK)\b")


@dataclass(frozen=True)
class LintIssue:
    """One lint finding.  ``severity`` is 'error', 'warning' or 'info'."""

    code: str
    severity: str
    message: str
    line: int
    col: int = 1
    filename: str = "<spans>"

    def __str__(self) -> str:
        return (
            f"{self.filename}:{self.line}:{self.col}: {self.severity} {self.code}: {self.message}"
        )


def _pos(node: ast.Node) -> tuple[int, int]:
    if node.span is not None:
        return node.span.line, node.span.col
    return 1, 1


def _line_rules(source: str, filename: str, max_line_length: int) -> list[LintIssue]:
    issues: list[LintIssue] = []
    lines = source.split("\n")
    blank_run = 0
    for number, line in enumerate(lines, start=1):
        if line != line.rstrip():
            issues.append(
                LintIssue(
                    "ST001",
                    "warning",
                    "trailing whitespace",
                    number,
                    len(line.rstrip()) + 1,
                    filename,
                )
            )
        if len(line) > max_line_length:
            issues.append(
                LintIssue(
                    "ST002",
                    "warning",
                    f"line too long ({len(line)} > {max_line_length})",
                    number,
                    max_line_length + 1,
                    filename,
                )
            )
        indent = line[: len(line) - len(line.lstrip())]
        if "\t" in indent:
            issues.append(
                LintIssue(
                    "ST008",
                    "warning",
                    "tab used for indentation",
                    number,
                    indent.index("\t") + 1,
                    filename,
                )
            )
        if line.strip() == "":
            blank_run += 1
            if blank_run == 3:
                issues.append(
                    LintIssue(
                        "ST009",
                        "warning",
                        "more than two consecutive blank lines",
                        number,
                        1,
                        filename,
                    )
                )
        else:
            blank_run = 0
    if source and not source.endswith("\n"):
        issues.append(
            LintIssue(
                "ST009",
                "warning",
                "missing final newline",
                len(lines),
                len(lines[-1]) + 1,
                filename,
            )
        )
    # TODO markers, in comments only (not string literals).
    try:
        comments = _extract_comments(source, filename)
    except FormatError:
        comments = []
    for comment in comments:
        for offset, text in enumerate(comment.text.split("\n")):
            match = _TODO.search(text)
            if match:
                issues.append(
                    LintIssue(
                        "ST003",
                        "info",
                        f"{match.group(1)} comment",
                        comment.line + offset,
                        comment.col + match.start() if offset == 0 else match.start() + 1,
                        filename,
                    )
                )
    return issues


def _referenced_names(program: ast.Program) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(program):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.TypeExpr):
            names.add(node.name.split(".")[0])
        elif isinstance(node, ast.ClassDecl):
            for base in node.bases + node.interfaces:
                names.add(base.split(".")[0])
        elif isinstance(node, ast.InterfaceDecl):
            for base in node.extends:
                names.add(base.split(".")[0])
    return names


def _import_bindings(node: ast.Import) -> list[str]:
    if node.names is not None:
        return [alias or name for name, alias in node.names]
    if node.alias:
        return [node.alias]
    # `import spanstack.ai` / `import python:math` bind the last segment.
    return [node.path.rsplit(".", 1)[-1]]


def _ast_rules(program: ast.Program, filename: str) -> list[LintIssue]:
    issues: list[LintIssue] = []
    referenced = _referenced_names(program)

    def naming(node: ast.Node, name: str, pattern: re.Pattern[str], what: str, style: str) -> None:
        if not pattern.match(name):
            line, col = _pos(node)
            issues.append(
                LintIssue(
                    "ST004",
                    "warning",
                    f"{what} '{name}' should be {style}",
                    line,
                    col,
                    filename,
                )
            )

    # Function nesting depth, so top-level declarations (the module's
    # public surface) are exempt from the unused-variable rule.
    def visit(node: ast.Node, in_function: bool) -> None:
        if isinstance(node, ast.Import):
            for bound in _import_bindings(node):
                if bound not in referenced and not bound.startswith("_"):
                    line, col = _pos(node)
                    issues.append(
                        LintIssue(
                            "ST005",
                            "warning",
                            f"unused import '{bound}'",
                            line,
                            col,
                            filename,
                        )
                    )
        elif isinstance(node, ast.FunctionDecl):
            naming(node, node.name, _SNAKE, "function name", "snake_case")
            for param in node.params:
                naming(param, param.name, _SNAKE, "parameter name", "snake_case")
            untyped = [p.name for p in node.params if p.type is None]
            missing_return = node.return_type is None and node.name not in ("init", "main")
            if untyped or missing_return:
                parts = []
                if untyped:
                    parts.append(f"untyped parameter(s): {', '.join(untyped)}")
                if missing_return:
                    parts.append("no return type")
                line, col = _pos(node)
                issues.append(
                    LintIssue(
                        "ST007",
                        "warning",
                        f"function '{node.name}' missing type hints ({'; '.join(parts)})",
                        line,
                        col,
                        filename,
                    )
                )
            in_function = True
        elif isinstance(node, ast.ClassDecl):
            naming(node, node.name, _PASCAL, f"{node.kind} name", "PascalCase")
        elif isinstance(node, ast.InterfaceDecl):
            naming(node, node.name, _PASCAL, "interface name", "PascalCase")
        elif isinstance(node, ast.EnumDecl):
            naming(node, node.name, _PASCAL, "enum name", "PascalCase")
            for variant, _value in node.variants:
                if not _PASCAL.match(variant):
                    line, col = _pos(node)
                    issues.append(
                        LintIssue(
                            "ST004",
                            "warning",
                            f"enum variant '{variant}' should be PascalCase",
                            line,
                            col,
                            filename,
                        )
                    )
        elif isinstance(node, ast.FieldDecl):
            naming(node, node.name, _SNAKE, "field name", "snake_case")
        elif isinstance(node, ast.VarDecl):
            if node.kind == "const":
                naming(node, node.name, _UPPER_SNAKE, "const name", "UPPER_SNAKE_CASE")
            else:
                naming(node, node.name, _SNAKE, "variable name", "snake_case")
            if in_function and node.name not in referenced and not node.name.startswith("_"):
                line, col = _pos(node)
                issues.append(
                    LintIssue(
                        "ST006",
                        "warning",
                        f"unused variable '{node.name}'",
                        line,
                        col,
                        filename,
                    )
                )
        elif isinstance(node, ast.ForIn):
            naming(node, node.var, _SNAKE, "loop variable", "snake_case")
            if node.var not in referenced and not node.var.startswith("_"):
                line, col = _pos(node)
                issues.append(
                    LintIssue(
                        "ST006",
                        "warning",
                        f"unused loop variable '{node.var}'",
                        line,
                        col,
                        filename,
                    )
                )
        for child in ast.child_nodes(node):
            visit(child, in_function)

    visit(program, in_function=False)
    return issues


def lint_source(
    source: str,
    *,
    filename: str = "<spans>",
    max_line_length: int = 100,
    disabled: frozenset[str] | set[str] | None = None,
) -> list[LintIssue]:
    """Lint ``.spans`` source; issues sorted by line, column, code.

    View sources (``@view`` first line) are pages, not programs, and lint
    clean.
    """
    if is_view_source(source):
        return []
    issues = _line_rules(source, filename, max_line_length)
    try:
        program = parse(source, filename)
    except SpanstackSyntaxError as error:
        for diagnostic in error.diagnostics:
            line, col = (
                (diagnostic.span.line, diagnostic.span.col)
                if diagnostic.span is not None
                else (1, 1)
            )
            issues.append(LintIssue("ST000", "error", diagnostic.message, line, col, filename))
    else:
        issues.extend(_ast_rules(program, filename))
    if disabled:
        issues = [issue for issue in issues if issue.code not in disabled]
    issues.sort(key=lambda issue: (issue.line, issue.col, issue.code))
    return issues


lint_spans = lint_source
