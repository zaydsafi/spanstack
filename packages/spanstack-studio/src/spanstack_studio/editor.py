# Editor services for Spanstack Studio and the LSP server: language
# detection, diagnostics, symbols, completion, hover, definition, format.
#
# Positions are 1-based (line and column) throughout this module, matching
# the Studio HTTP API.  The LSP package converts to/from 0-based.
# Formatting honesty: Python uses ``ruff format`` when a ruff binary is on
# PATH, JSON is re-indented when it parses, everything else (including
# .spans) gets only trailing-whitespace/final-newline normalisation --
# there is no Spanstack code formatter yet.
from __future__ import annotations

import ast as py_ast
import builtins as py_builtins
import json
import keyword as py_keyword
import re
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import Any

from spanstack_language import check_source, parse_source
from spanstack_language.lexer import KEYWORDS as SPANSTACK_KEYWORDS
from spanstack_language.stdlib import get_stdlib_module

from spanstack_studio.workspace import Workspace

_EXTENSION_LANGUAGES = {
    ".spans": "spanstack",
    ".py": "python",
    ".pyi": "python",
    ".js": "javascript",
    ".mjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".jsx": "javascript",
    ".json": "json",
    ".toml": "toml",
    ".md": "markdown",
    ".html": "html",
    ".css": "css",
    ".rs": "rust",
    ".sh": "shell",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".txt": "text",
}
_FILENAME_LANGUAGES = {"Dockerfile": "dockerfile", "Makefile": "makefile"}

SPANSTACK_BUILTINS: dict[str, str] = {
    "print": "print(values...) — write values to stdout, space separated.",
    "len": "len(value) -> Int — length of a list, dict or string.",
    "str": "str(value) -> String — Spanstack display conversion.",
    "int": "int(value) -> Int — convert to an integer.",
    "float": "float(value) -> Float — convert to a float.",
    "bool": "bool(value) -> Bool — Spanstack truthiness conversion.",
    "type_of": "type_of(value) -> String — runtime type name.",
    "range": "range(stop) / range(start, stop[, step]) — integer range.",
    "assert": "assert(condition[, message]) — throw when condition is falsy.",
    "gather": "gather(awaitables...) — await several async calls together.",
    "args": "args — command-line arguments as a list of strings.",
}

SPANSTACK_KEYWORD_DOCS: dict[str, str] = {
    "function": "function name(params) [-> Type] { ... } — declare a function.",
    "async": "async function — declares a function returning an awaitable.",
    "await": "await expr — wait for an async call to finish.",
    "class": "class Name [extends Base] [implements Iface] { ... }",
    "interface": "interface Name { function method(...) } — method contract.",
    "struct": "struct Name { field: Type } — plain data type.",
    "trait": "trait Name { ... } — reusable method bundle mixed into classes.",
    "enum": "enum Name { Variant, Other = 1 } — enumerated variants.",
    "let": "let name [= value] — immutable-by-convention binding.",
    "var": "var name [= value] — mutable binding.",
    "const": "const name = value — binding that cannot be reassigned.",
    "if": "if condition { ... } else { ... }",
    "else": "else { ... } — the alternative branch of an if.",
    "while": "while condition { ... }",
    "for": "for item in iterable { ... }",
    "return": "return [value] — exit the current function.",
    "import": "import module.path / import python:module — bring names in.",
    "module": "module dotted.name — declare this file's module name.",
    "match": "match subject { pattern => ... } — pattern matching.",
    "try": "try { ... } catch (e: Type) { ... } finally { ... }",
    "throw": "throw value — raise a catchable value.",
    "new": "new Class(args) — construct an instance (init runs).",
    "this": "this — the current instance inside a method.",
    "super": "super.method() — call the base class implementation.",
    "private": "private — member visible only inside the defining class.",
    "public": "public — member visible everywhere (the default).",
    "static": "static — member belongs to the class, not instances.",
    "fn": "fn(params) => expr — anonymous function (lambda).",
    "true": "true — boolean true.",
    "false": "false — boolean false.",
    "null": "null — the absence of a value.",
}

STDLIB_MODULES = (
    "spanstack.math",
    "spanstack.string",
    "spanstack.json",
    "spanstack.http",
    "spanstack.time",
    "spanstack.random",
    "spanstack.ai",
)

_WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def detect_language(path: str) -> str:
    name = Path(path).name
    if name in _FILENAME_LANGUAGES:
        return _FILENAME_LANGUAGES[name]
    return _EXTENSION_LANGUAGES.get(Path(name).suffix.lower(), "plaintext")


def word_at(content: str, line: int, column: int) -> tuple[str, int, int]:
    """Word under a 1-based cursor; returns (word, start_col, end_col)."""
    lines = content.splitlines()
    if not 1 <= line <= len(lines):
        return "", column, column
    text = lines[line - 1]
    index = min(max(column - 1, 0), len(text))
    start = index
    while start > 0 and (text[start - 1].isalnum() or text[start - 1] == "_"):
        start -= 1
    end = index
    while end < len(text) and (text[end].isalnum() or text[end] == "_"):
        end += 1
    return text[start:end], start + 1, end + 1


def _prefix_at(content: str, line: int, column: int) -> str:
    lines = content.splitlines()
    if not 1 <= line <= len(lines):
        return ""
    text = lines[line - 1][: max(column - 1, 0)]
    match = _WORD_RE.search(text[::-1])
    if match is None or match.start() != 0:
        # Only a word immediately left of the cursor is a prefix; a dot
        # right before the cursor means an empty member prefix.
        return ""
    return match.group(0)[::-1]


def _line_before(content: str, line: int, column: int) -> str:
    lines = content.splitlines()
    if not 1 <= line <= len(lines):
        return ""
    return lines[line - 1][: max(column - 1, 0)]


# -- diagnostics ---------------------------------------------------------------


def diagnostics_for(path: str, content: str) -> list[dict[str, Any]]:
    language = detect_language(path)
    if language == "spanstack":
        return _spanstack_diagnostics(path, content)
    if language == "python":
        return _python_diagnostics(path, content)
    if language == "json":
        return _json_diagnostics(content)
    if language == "toml":
        return _toml_diagnostics(content)
    return []


def _diag(line: int, column: int, severity: str, message: str, source: str) -> dict[str, Any]:
    return {
        "line": max(1, line),
        "column": max(1, column),
        "severity": severity,
        "message": message,
        "source": source,
    }


def _spanstack_diagnostics(path: str, content: str) -> list[dict[str, Any]]:
    diagnostics = []
    for diag in check_source(content, filename=path):
        line = diag.span.line if diag.span else 1
        column = diag.span.col if diag.span else 1
        entry = _diag(line, column, diag.severity, diag.message, "spanstack")
        entry["code"] = diag.code
        diagnostics.append(entry)
    return diagnostics


def _python_diagnostics(path: str, content: str) -> list[dict[str, Any]]:
    diagnostics: list[dict[str, Any]] = []
    try:
        compile(content, path or "<studio>", "exec")
    except SyntaxError as exc:
        diagnostics.append(_diag(exc.lineno or 1, exc.offset or 1, "error", exc.msg, "python"))
        return diagnostics
    diagnostics.extend(_ruff_diagnostics(path, content))
    return diagnostics


def _ruff_diagnostics(path: str, content: str) -> list[dict[str, Any]]:
    ruff = shutil.which("ruff")
    if ruff is None:
        return []
    try:
        result = subprocess.run(
            [
                ruff,
                "check",
                "--stdin-filename",
                path or "untitled.py",
                "--output-format",
                "json",
                "-",
            ],
            input=content,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        findings = json.loads(result.stdout or "[]")
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return []
    diagnostics = []
    for finding in findings[:100]:
        location = finding.get("location") or {}
        code = str(finding.get("code") or "")
        severity = "error" if code.startswith(("E9", "F8")) else "warning"
        entry = _diag(
            int(location.get("row") or 1),
            int(location.get("column") or 1),
            severity,
            str(finding.get("message") or code),
            "ruff",
        )
        entry["code"] = code
        diagnostics.append(entry)
    return diagnostics


def _json_diagnostics(content: str) -> list[dict[str, Any]]:
    if not content.strip():
        return []
    try:
        json.loads(content)
    except json.JSONDecodeError as exc:
        return [_diag(exc.lineno, exc.colno, "error", exc.msg, "json")]
    return []


def _toml_diagnostics(content: str) -> list[dict[str, Any]]:
    try:
        tomllib.loads(content)
    except tomllib.TOMLDecodeError as exc:
        match = re.search(r"line (\d+).*?column (\d+)", str(exc))
        line = int(match.group(1)) if match else 1
        column = int(match.group(2)) if match else 1
        return [_diag(line, column, "error", str(exc), "toml")]
    return []


# -- symbols ---------------------------------------------------------------------


def symbols_for(path: str, content: str) -> list[dict[str, Any]]:
    language = detect_language(path)
    if language == "spanstack":
        return _spanstack_symbols(content)
    if language == "python":
        return _python_symbols(content)
    return []


def _symbol(
    name: str, kind: str, line: int, column: int, container: str | None = None
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "name": name,
        "kind": kind,
        "line": max(1, line),
        "column": max(1, column),
    }
    if container:
        entry["container"] = container
    return entry


def _spanstack_symbols(content: str) -> list[dict[str, Any]]:
    try:
        program = parse_source(content)
    except Exception:  # noqa: BLE001 - broken source: no symbols, diagnostics cover it
        return []
    symbols: list[dict[str, Any]] = []

    def span_of(node: Any) -> tuple[int, int]:
        span = getattr(node, "span", None)
        return (span.line, span.col) if span else (1, 1)

    def visit(node: Any, container: str | None) -> None:
        kind = type(node).__name__
        if kind == "FunctionDecl":
            line, column = span_of(node)
            symbols.append(
                _symbol(node.name, "method" if container else "function", line, column, container)
            )
            if node.body is not None:
                for stmt in node.body.statements:
                    visit(stmt, node.name)
        elif kind == "ClassDecl":
            line, column = span_of(node)
            symbols.append(_symbol(node.name, node.kind or "class", line, column, container))
            for member in node.members:
                member_kind = type(member).__name__
                m_line, m_column = span_of(member)
                if member_kind == "FunctionDecl":
                    symbols.append(_symbol(member.name, "method", m_line, m_column, node.name))
                    if member.body is not None:
                        for stmt in member.body.statements:
                            visit(stmt, member.name)
                elif member_kind == "FieldDecl":
                    symbols.append(_symbol(member.name, "field", m_line, m_column, node.name))
        elif kind == "InterfaceDecl":
            line, column = span_of(node)
            symbols.append(_symbol(node.name, "interface", line, column, container))
            for method in node.methods:
                m_line, m_column = span_of(method)
                symbols.append(_symbol(method.name, "method", m_line, m_column, node.name))
        elif kind == "EnumDecl":
            line, column = span_of(node)
            symbols.append(_symbol(node.name, "enum", line, column, container))
            for variant in node.variants:
                name = variant[0] if isinstance(variant, tuple) else str(variant)
                symbols.append(_symbol(name, "variant", line, column, node.name))
        elif kind == "VarDecl":
            line, column = span_of(node)
            symbols.append(_symbol(node.name, "variable", line, column, container))
        else:
            for child in _child_statements(node):
                visit(child, container)

    for stmt in program.body:
        visit(stmt, None)
    return symbols


def _child_statements(node: Any) -> list[Any]:
    children: list[Any] = []
    for attr in ("statements", "then_branch", "else_branch", "body", "finally_body"):
        value = getattr(node, attr, None)
        if value is None:
            continue
        if isinstance(value, list):
            children.extend(value)
        elif type(value).__name__ == "Block":
            children.extend(value.statements)
        else:
            children.append(value)
    for catch in getattr(node, "catches", None) or []:
        children.extend(catch.body.statements)
    return children


def _python_symbols(content: str) -> list[dict[str, Any]]:
    try:
        tree = py_ast.parse(content)
    except SyntaxError:
        return []
    symbols: list[dict[str, Any]] = []

    def visit(node: py_ast.AST, container: str | None, top: bool) -> None:
        for child in py_ast.iter_child_nodes(node):
            if isinstance(child, (py_ast.FunctionDef, py_ast.AsyncFunctionDef)):
                kind = "method" if container else "function"
                symbols.append(
                    _symbol(child.name, kind, child.lineno, child.col_offset + 1, container)
                )
                visit(child, child.name, False)
            elif isinstance(child, py_ast.ClassDef):
                symbols.append(
                    _symbol(child.name, "class", child.lineno, child.col_offset + 1, container)
                )
                visit(child, child.name, False)
            elif isinstance(child, (py_ast.Assign, py_ast.AnnAssign)) and (top or container):
                targets = child.targets if isinstance(child, py_ast.Assign) else [child.target]
                for target in targets:
                    if isinstance(target, py_ast.Name):
                        symbols.append(
                            _symbol(
                                target.id,
                                "field" if container else "variable",
                                target.lineno,
                                target.col_offset + 1,
                                container,
                            )
                        )
            else:
                visit(child, container, False)

    visit(tree, None, True)
    return symbols


def workspace_symbols(
    workspace: Workspace, languages: tuple[str, ...] = ("spanstack", "python"), limit: int = 200
) -> list[dict[str, Any]]:
    """Symbols across workspace source files, each with its relative path."""
    found: list[dict[str, Any]] = []
    for file_path in workspace.iter_text_files():
        if detect_language(file_path.name) not in languages:
            continue
        try:
            content = file_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for symbol in symbols_for(file_path.name, content):
            found.append({**symbol, "path": workspace.relative(file_path)})
            if len(found) >= limit * 10:
                return found
    return found


# -- completion / hover / definition ----------------------------------------------


def _stdlib_members(module_name: str) -> list[str]:
    module = get_stdlib_module(module_name)
    if module is None:
        return []
    return [name for name in vars(module) if not name.startswith("_")]


def completions_for(
    path: str,
    content: str,
    line: int,
    column: int,
    workspace: Workspace | None = None,
) -> list[dict[str, Any]]:
    language = detect_language(path)
    prefix = _prefix_at(content, line, column)
    before = _line_before(content, line, column)
    items: list[dict[str, Any]] = []

    def add(label: str, kind: str, detail: str | None = None) -> None:
        if prefix and not label.lower().startswith(prefix.lower()):
            return
        if any(item["label"] == label and item["kind"] == kind for item in items):
            return
        entry: dict[str, Any] = {"label": label, "kind": kind}
        if detail:
            entry["detail"] = detail
        items.append(entry)

    # Member completion after "spanstack." or a stdlib alias like "math."
    dotted = re.search(r"([A-Za-z_][\w.]*)\.([A-Za-z_]*)$", before)
    if language == "spanstack" and dotted:
        owner = dotted.group(1)
        if owner == "spanstack":
            for module_name in STDLIB_MODULES:
                add(module_name.split(".", 1)[1], "module", module_name)
            return items
        module_name = owner if owner in STDLIB_MODULES else f"spanstack.{owner}"
        members = _stdlib_members(module_name)
        if members:
            for member in members:
                add(member, "function", module_name)
            return items

    if language == "spanstack":
        for keyword_name in sorted(SPANSTACK_KEYWORDS):
            add(keyword_name, "keyword", SPANSTACK_KEYWORD_DOCS.get(keyword_name))
        for name, doc in SPANSTACK_BUILTINS.items():
            add(name, "function" if name != "args" else "variable", doc)
        for module_name in STDLIB_MODULES:
            add(module_name, "module", f"import {module_name}")
            for member in _stdlib_members(module_name):
                add(member, "function", module_name)
    elif language == "python":
        for keyword_name in py_keyword.kwlist:
            add(keyword_name, "keyword")
        for name in ("print", "len", "str", "int", "float", "bool", "list", "dict", "range"):
            add(name, "function", "builtin")
    else:
        return []

    for symbol in symbols_for(path, content):
        add(symbol["name"], symbol["kind"], f"{path}:{symbol['line']}")
    if workspace is not None:
        languages = ("spanstack",) if language == "spanstack" else ("python",)
        for symbol in workspace_symbols(workspace, languages):
            add(symbol["name"], symbol["kind"], f"{symbol['path']}:{symbol['line']}")
    return items[:200]


def hover_for(
    path: str,
    content: str,
    line: int,
    column: int,
    workspace: Workspace | None = None,
) -> str | None:
    language = detect_language(path)
    word, _start, _end = word_at(content, line, column)
    if not word:
        return None
    before = _line_before(content, line, column)
    dotted = re.search(r"([A-Za-z_][\w.]*)\.([A-Za-z_]*)$", before + word)
    if language == "spanstack":
        if word in SPANSTACK_KEYWORD_DOCS:
            return SPANSTACK_KEYWORD_DOCS[word]
        if word in SPANSTACK_BUILTINS:
            return SPANSTACK_BUILTINS[word]
        if dotted:
            owner = dotted.group(1)
            module_name = owner if owner in STDLIB_MODULES else f"spanstack.{owner}"
            if word in _stdlib_members(module_name):
                return f"{module_name}.{word} — Spanstack standard library."
        if f"spanstack.{word}" in STDLIB_MODULES:
            members = ", ".join(_stdlib_members(f"spanstack.{word}"))
            return f"spanstack.{word} — standard library module ({members})."
    if language == "python":
        if py_keyword.iskeyword(word):
            return f"{word} — Python keyword."
        builtin = getattr(py_builtins, word, None)
        if builtin is not None and getattr(builtin, "__doc__", None):
            first = str(builtin.__doc__).strip().splitlines()[0]
            return f"{word} — {first}"
    for symbol in symbols_for(path, content):
        if symbol["name"] == word:
            container = f" in {symbol['container']}" if symbol.get("container") else ""
            return f"{symbol['kind']} {word}{container} — {path}:{symbol['line']}"
    if workspace is not None:
        languages = (
            ("spanstack", "python") if language not in ("spanstack", "python") else (language,)
        )
        for symbol in workspace_symbols(workspace, languages):
            if symbol["name"] == word:
                return f"{symbol['kind']} {word} — {symbol['path']}:{symbol['line']}"
    return None


def definition_for(
    path: str,
    content: str,
    line: int,
    column: int,
    workspace: Workspace | None = None,
) -> list[dict[str, Any]]:
    language = detect_language(path)
    word, _start, _end = word_at(content, line, column)
    if not word:
        return []
    locations: list[dict[str, Any]] = []
    for symbol in symbols_for(path, content):
        if symbol["name"] == word:
            locations.append({"path": path, "line": symbol["line"], "column": symbol["column"]})
    if workspace is not None:
        languages = (
            ("spanstack", "python") if language not in ("spanstack", "python") else (language,)
        )
        for symbol in workspace_symbols(workspace, languages):
            if symbol["name"] != word or symbol["path"] == path:
                continue
            locations.append(
                {"path": symbol["path"], "line": symbol["line"], "column": symbol["column"]}
            )
    return locations


# -- formatting ---------------------------------------------------------------------


def _basic_format(content: str) -> str:
    lines = [line.rstrip() for line in content.splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines) + "\n" if lines else ""


def format_content(path: str, content: str) -> tuple[str, bool]:
    """Return (formatted, changed).  See module docstring for honesty notes."""
    language = detect_language(path)
    formatted: str | None = None
    if language == "python":
        ruff = shutil.which("ruff")
        if ruff is not None:
            try:
                result = subprocess.run(
                    [ruff, "format", "--stdin-filename", path or "untitled.py", "-"],
                    input=content,
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                if result.returncode == 0 and result.stdout:
                    formatted = result.stdout
            except (OSError, subprocess.TimeoutExpired):
                formatted = None
    elif language == "json" and content.strip():
        try:
            formatted = json.dumps(json.loads(content), indent=2, ensure_ascii=False) + "\n"
        except ValueError:
            formatted = None
    if formatted is None:
        formatted = _basic_format(content)
    return formatted, formatted != content
