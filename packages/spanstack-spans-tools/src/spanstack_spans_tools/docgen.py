"""Markdown documentation generator for ``.spans`` source.

    markdown = generate_docs(source, filename="greeter.spans")

Signatures come from the real ``spanstack_language`` parser AST;
documentation text is the contiguous ``//``/``#`` comment block directly
above a declaration (decorator lines in between are skipped over), and
the comment block above the ``module`` line becomes the page intro.
Private members (``private`` or ``_``-prefixed) are omitted unless
``include_private=True``.  Unparseable source raises
``SpanstackSyntaxError`` -- docs are not generated from broken code.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from spanstack_language import ast_nodes as ast
from spanstack_language import is_view_source, parse

__all__ = [
    "Symbol",
    "extract_symbols",
    "generate_docs",
    "generate_markdown",
    "generate_project_docs",
]


@dataclass
class Symbol:
    """One documented declaration (members nest under their owner)."""

    kind: str  # function|method|class|struct|trait|interface|enum|
    #            field|variant|constant|variable|import
    name: str
    signature: str
    doc: str = ""
    line: int = 1
    members: list[Symbol] = field(default_factory=list)


# -- source rendering helpers -------------------------------------------------


def _render_type(type_expr: ast.TypeExpr | None) -> str:
    if type_expr is None:
        return ""
    text = type_expr.name
    if type_expr.args:
        text += "[" + ", ".join(_render_type(arg) for arg in type_expr.args) + "]"
    if type_expr.optional:
        text += "?"
    return text


def _render_expr(node: ast.Node | None) -> str:
    if node is None:
        return ""
    if isinstance(node, ast.Literal):
        if node.kind == "string":
            return json.dumps(node.value, ensure_ascii=False)
        if node.kind == "bool":
            return "true" if node.value else "false"
        if node.kind == "null":
            return "null"
        return repr(node.value)
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Binary):
        return f"{_render_expr(node.left)} {node.op} {_render_expr(node.right)}"
    if isinstance(node, ast.Unary):
        return f"{node.op}{_render_expr(node.operand)}"
    if isinstance(node, ast.Call):
        args = [_render_expr(arg) for arg in node.args]
        args += [f"{name}={_render_expr(value)}" for name, value in node.kwargs]
        return f"{_render_expr(node.func)}({', '.join(args)})"
    if isinstance(node, ast.Member):
        joiner = "?." if node.optional else "."
        return f"{_render_expr(node.obj)}{joiner}{node.name}"
    if isinstance(node, ast.Index):
        return f"{_render_expr(node.obj)}[{_render_expr(node.index)}]"
    if isinstance(node, ast.ListLit):
        return "[" + ", ".join(_render_expr(e) for e in node.elements) + "]"
    if isinstance(node, ast.DictLit):
        pairs = ", ".join(f"{_render_expr(k)}: {_render_expr(v)}" for k, v in node.pairs)
        return "{" + pairs + "}"
    if isinstance(node, ast.Ternary):
        return (
            f"{_render_expr(node.cond)} ? {_render_expr(node.then_expr)}"
            f" : {_render_expr(node.else_expr)}"
        )
    if isinstance(node, ast.InterpolatedString):
        chunks = []
        for part in node.parts:
            if isinstance(part, str):
                chunks.append(part)
            else:
                chunks.append("{" + _render_expr(part) + "}")
        return json.dumps("".join(chunks), ensure_ascii=False)
    if isinstance(node, ast.Await):
        return f"await {_render_expr(node.expr)}"
    if isinstance(node, ast.Lambda):
        params = ", ".join(_render_param(p) for p in node.params)
        return f"fn({params}) => ..."
    if isinstance(node, ast.Match):
        return f"match {_render_expr(node.subject)} {{ ... }}"
    return "..."


def _render_param(param: ast.Param) -> str:
    text = ("..." if param.variadic else "") + param.name
    if param.type is not None:
        text += f": {_render_type(param.type)}"
    if param.default is not None:
        text += f" = {_render_expr(param.default)}"
    return text


def _function_signature(node: ast.FunctionDecl) -> str:
    parts = []
    if node.visibility == "private":
        parts.append("private")
    if node.is_static:
        parts.append("static")
    if node.is_async:
        parts.append("async")
    params = ", ".join(_render_param(p) for p in node.params)
    parts.append(f"function {node.name}({params})")
    signature = " ".join(parts)
    if node.return_type is not None:
        signature += f" -> {_render_type(node.return_type)}"
    return signature


def _field_signature(node: ast.FieldDecl) -> str:
    parts = []
    if node.visibility == "private":
        parts.append("private")
    if node.is_static:
        parts.append("static")
    text = node.name
    if node.type is not None:
        text += f": {_render_type(node.type)}"
    if node.default is not None:
        text += f" = {_render_expr(node.default)}"
    parts.append(text)
    return " ".join(parts)


# -- comment attachment ---------------------------------------------------------


def _doc_above(lines: list[str], line_number: int) -> str:
    """Contiguous // or # comment block directly above ``line_number``
    (1-based), skipping decorator lines."""
    index = line_number - 2
    while index >= 0 and lines[index].strip().startswith("@"):
        index -= 1
    collected: list[str] = []
    while index >= 0:
        stripped = lines[index].strip()
        if stripped.startswith("//"):
            collected.append(stripped[2:].strip())
        elif stripped.startswith("#"):
            collected.append(stripped[1:].strip())
        else:
            break
        index -= 1
    collected.reverse()
    return "\n".join(collected).strip()


def _is_private(name: str, visibility: str = "public") -> bool:
    return visibility == "private" or name.startswith("_")


# -- symbol extraction ------------------------------------------------------------


def _symbols_from(program: ast.Program, lines: list[str], include_private: bool) -> list[Symbol]:
    symbols: list[Symbol] = []

    def doc(node: ast.Node) -> str:
        return _doc_above(lines, node.span.line) if node.span else ""

    def line_of(node: ast.Node) -> int:
        return node.span.line if node.span else 1

    for imp_node in program.imports:
        if imp_node.names is not None:
            names = ", ".join(
                f"{name} as {alias}" if alias else name for name, alias in imp_node.names
            )
            signature = f"from {imp_node.path} import {names}"
        else:
            signature = f"import {imp_node.path}"
            if imp_node.alias:
                signature += f" as {imp_node.alias}"
        symbols.append(Symbol("import", imp_node.path, signature, doc(imp_node), line_of(imp_node)))

    for body_node in program.body:
        node: ast.Node = body_node
        if isinstance(node, ast.FunctionDecl):
            if _is_private(node.name, node.visibility) and not include_private:
                continue
            symbols.append(
                Symbol(
                    "function",
                    node.name,
                    _function_signature(node),
                    doc(node),
                    line_of(node),
                )
            )
        elif isinstance(node, ast.ClassDecl):
            if _is_private(node.name) and not include_private:
                continue
            signature = f"{node.kind} {node.name}"
            if node.bases:
                signature += " extends " + ", ".join(node.bases)
            if node.interfaces:
                signature += " implements " + ", ".join(node.interfaces)
            symbol = Symbol(node.kind, node.name, signature, doc(node), line_of(node))
            for member in node.members:
                if isinstance(member, ast.FunctionDecl):
                    if _is_private(member.name, member.visibility) and not include_private:
                        continue
                    symbol.members.append(
                        Symbol(
                            "method",
                            member.name,
                            _function_signature(member),
                            doc(member),
                            line_of(member),
                        )
                    )
                elif isinstance(member, ast.FieldDecl):
                    if _is_private(member.name, member.visibility) and not include_private:
                        continue
                    symbol.members.append(
                        Symbol(
                            "field",
                            member.name,
                            _field_signature(member),
                            doc(member),
                            line_of(member),
                        )
                    )
            symbols.append(symbol)
        elif isinstance(node, ast.InterfaceDecl):
            if _is_private(node.name) and not include_private:
                continue
            signature = f"interface {node.name}"
            if node.extends:
                signature += " extends " + ", ".join(node.extends)
            symbol = Symbol("interface", node.name, signature, doc(node), line_of(node))
            for method in node.methods:
                if _is_private(method.name, method.visibility) and not include_private:
                    continue
                symbol.members.append(
                    Symbol(
                        "method",
                        method.name,
                        _function_signature(method),
                        doc(method),
                        line_of(method),
                    )
                )
            symbols.append(symbol)
        elif isinstance(node, ast.EnumDecl):
            if _is_private(node.name) and not include_private:
                continue
            symbol = Symbol("enum", node.name, f"enum {node.name}", doc(node), line_of(node))
            for variant, value in node.variants:
                signature = variant
                if value is not None:
                    signature += f" = {_render_expr(value)}"
                symbol.members.append(Symbol("variant", variant, signature, "", line_of(node)))
            symbols.append(symbol)
        elif isinstance(node, ast.VarDecl):
            if _is_private(node.name) and not include_private:
                continue
            signature = f"{node.kind} {node.name}"
            if node.type is not None:
                signature += f": {_render_type(node.type)}"
            if node.initializer is not None:
                signature += f" = {_render_expr(node.initializer)}"
            kind = "constant" if node.kind == "const" else "variable"
            symbols.append(Symbol(kind, node.name, signature, doc(node), line_of(node)))
    return symbols


def extract_symbols(
    source: str, *, filename: str = "<spans>", include_private: bool = False
) -> list[Symbol]:
    """Top-level documented symbols (members nested) in source order."""
    program = parse(source, filename)
    return _symbols_from(program, source.split("\n"), include_private)


# -- markdown rendering -------------------------------------------------------------

_VIEW_DIRECTIVE = re.compile(
    r"@(extends|section|yield|include|component|method)\s*\(\s*[\"']([^\"']+)[\"']"
)
_VIEW_BARE_DIRECTIVE = re.compile(r"@(csrf|if|elseif|else|endif|foreach|endforeach)\b")


def _view_docs(source: str, *, filename: str, title: str | None) -> str:
    """Short Markdown page for a ``.spans`` view (not a program)."""
    if title is None:
        title = Path(filename).stem if filename != "<spans>" else "View"
    out = [
        f"# {title}",
        "",
        "_View (`.spans` page) — render with `spanstack_mvc.ViewEngine`._",
        "",
    ]
    named: dict[str, list[str]] = {}
    for directive, name in _VIEW_DIRECTIVE.findall(source):
        named.setdefault(directive, [])
        if name not in named[directive]:
            named[directive].append(name)
    labels = {
        "extends": "Extends layout",
        "section": "Sections",
        "yield": "Yields",
        "include": "Includes",
        "component": "Components",
        "method": "Method overrides",
    }
    for directive, label in labels.items():
        if named.get(directive):
            values = ", ".join(f"`{name}`" for name in named[directive])
            out += [f"- **{label}:** {values}"]
    bare = sorted(set(_VIEW_BARE_DIRECTIVE.findall(source)))
    if bare:
        out += ["- **Directives:** " + ", ".join(f"`@{name}`" for name in bare)]
    if len(out) > 4:
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def generate_docs(
    source: str,
    *,
    filename: str = "<spans>",
    title: str | None = None,
    include_private: bool = False,
) -> str:
    """Render Markdown API docs for one ``.spans`` source text.

    View sources (``@view`` first line) get a short page noting the view
    and the sections/directives it uses, instead of a parse error.
    """
    if is_view_source(source):
        return _view_docs(source, filename=filename, title=title)
    program = parse(source, filename)
    lines = source.split("\n")
    symbols = _symbols_from(program, lines, include_private)
    if title is None:
        title = program.module or (Path(filename).stem if filename != "<spans>" else "Module")
    out: list[str] = [f"# {title}", ""]
    if program.module:
        for number, text in enumerate(lines, start=1):
            if text.strip().startswith("module "):
                intro = _doc_above(lines, number)
                if intro:
                    out += [intro, ""]
                break
    imports = [s for s in symbols if s.kind == "import"]
    if imports:
        out += ["## Imports", ""]
        out += [f"- `{symbol.signature}`" for symbol in imports]
        out.append("")
    documented = [s for s in symbols if s.kind != "import"]
    if not documented:
        out += ["_No public symbols._", ""]
    for symbol in documented:
        out += [f"## {symbol.name}", "", "```spans", symbol.signature, "```", ""]
        if symbol.doc:
            out += [symbol.doc, ""]
        for member in symbol.members:
            out += [
                f"### {member.name}",
                "",
                "```spans",
                member.signature,
                "```",
                "",
            ]
            if member.doc:
                out += [member.doc, ""]
    return "\n".join(out).rstrip() + "\n"


generate_markdown = generate_docs


def generate_project_docs(sources: Mapping[str, str], *, include_private: bool = False) -> str:
    """Combined docs for several files: ``{filename: source}`` in order."""
    pages = [
        generate_docs(source, filename=name, include_private=include_private)
        for name, source in sources.items()
    ]
    return "\n---\n\n".join(page.rstrip() for page in pages) + "\n"
