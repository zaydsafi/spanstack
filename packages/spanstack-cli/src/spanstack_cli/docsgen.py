# Documentation site generator (Milestone 12).
#
# Stdlib-only markdown -> branded static HTML. This is a deliberately
# small markdown subset (headings, paragraphs, lists, tables, fenced
# code, blockquotes, inline code/bold/italic/links/images) -- not
# CommonMark. API reference is extracted with ``ast`` from source files;
# package code is never imported/executed. Brand palette:
# #6366F1 / #8B5CF6 / #06B6D4 / #101426.
from __future__ import annotations

import ast
import html
import json
import os
import posixpath
import re
import shutil
from pathlib import Path
from typing import Any

__all__ = [
    "ROOT_PAGES",
    "api_reference",
    "build_docs",
    "check_code_examples",
    "check_links",
    "extract_code_examples",
    "generate_api_reference",
    "markdown_to_html",
]

_CSS = """
:root{--indigo:#6366F1;--violet:#8B5CF6;--cyan:#06B6D4;--ink:#101426;
--bg:#ffffff;--fg:#101426;--muted:#5b6178;--card:#f4f5fb;--border:#e2e4f0}
html[data-theme=dark]{--bg:#101426;--fg:#e8eaf6;--muted:#a5aacd;
--card:#171c36;--border:#2a3054}
*{box-sizing:border-box}body{margin:0;font-family:Inter,system-ui,sans-serif;
background:var(--bg);color:var(--fg);display:flex;min-height:100vh}
nav{width:260px;flex:0 0 260px;padding:20px;border-right:1px solid var(--border);
background:var(--card);position:sticky;top:0;height:100vh;overflow:auto}
nav .brand{font-weight:800;font-size:20px;background:linear-gradient(90deg,
var(--indigo),var(--violet),var(--cyan));-webkit-background-clip:text;
background-clip:text;color:transparent}
nav a{display:block;color:var(--fg);text-decoration:none;padding:4px 8px;
border-radius:6px}nav a:hover{background:var(--border)}nav a.active{color:var(--indigo);
font-weight:700}main{flex:1;padding:32px 44px;max-width:920px;line-height:1.65}
header{display:flex;gap:10px;align-items:center;margin-bottom:20px;flex-wrap:wrap}
input[type=search]{flex:1;min-width:180px;padding:8px 12px;border-radius:8px;
border:1px solid var(--border);background:var(--card);color:var(--fg)}
button,select{padding:8px 12px;border-radius:8px;border:1px solid var(--border);
background:var(--card);color:var(--fg);cursor:pointer}
pre{background:#101426;color:#e8eaf6;padding:16px;border-radius:10px;overflow:auto}
code{font-family:"JetBrains Mono",ui-monospace,monospace;font-size:.92em}
p code,li code,td code{background:var(--card);padding:1px 5px;border-radius:5px}
.tok-kw{color:#8B5CF6}.tok-str{color:#06B6D4}.tok-com{color:#7c84a8;font-style:italic}
.tok-num{color:#f0abfc}table{border-collapse:collapse;margin:16px 0}
th,td{border:1px solid var(--border);padding:6px 10px;text-align:left}
blockquote{border-left:4px solid var(--indigo);margin:16px 0;padding:4px 16px;
color:var(--muted)}a{color:var(--indigo)}#search-results a{display:block;padding:6px 0}
@media(max-width:760px){body{flex-direction:column}nav{width:auto;flex:none;
height:auto;position:static}}
"""

_JS = """
const root=document.documentElement;
const saved=localStorage.getItem('spanstack-docs-theme');
if(saved)root.dataset.theme=saved;
document.getElementById('theme-toggle').addEventListener('click',()=>{
 const next=root.dataset.theme==='dark'?'light':'dark';
 root.dataset.theme=next;localStorage.setItem('spanstack-docs-theme',next);});
let index=[];
fetch(document.body.dataset.searchIndex).then(r=>r.json()).then(d=>{index=d;});
const box=document.getElementById('search'),out=document.getElementById('search-results');
box.addEventListener('input',()=>{
 const q=box.value.trim().toLowerCase();out.innerHTML='';
 if(q.length<2)return;
 index.filter(p=>(p.title+' '+p.text).toLowerCase().includes(q)).slice(0,12)
  .forEach(p=>{const a=document.createElement('a');
   a.href=document.body.dataset.root+p.url;a.textContent=p.title;out.appendChild(a);});
});
"""

_KEYWORDS = {
    "def",
    "class",
    "return",
    "import",
    "from",
    "if",
    "else",
    "elif",
    "for",
    "while",
    "with",
    "as",
    "async",
    "await",
    "None",
    "True",
    "False",
    "lambda",
    "raise",
    "try",
    "except",
    "finally",
    "pass",
    "yield",
    "in",
    "is",
    "not",
    "and",
    "or",
    "global",
    "del",
}


def _highlight(code: str, lang: str) -> str:
    """Very small token highlighter (python-ish); input is escaped first."""
    if lang not in {"python", "py", ""}:
        return html.escape(code)
    out: list[str] = []
    token_re = re.compile(
        r"(#[^\n]*)|('(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\")|\b(\d[\d_.]*)\b|"
        r"\b([A-Za-z_][A-Za-z0-9_]*)\b"
    )
    pos = 0
    for m in token_re.finditer(code):
        out.append(html.escape(code[pos : m.start()]))
        comment, string, number, word = m.groups()
        if comment:
            out.append(f'<span class="tok-com">{html.escape(comment)}</span>')
        elif string:
            out.append(f'<span class="tok-str">{html.escape(string)}</span>')
        elif number:
            out.append(f'<span class="tok-num">{html.escape(number)}</span>')
        elif word in _KEYWORDS:
            out.append(f'<span class="tok-kw">{html.escape(word)}</span>')
        else:
            out.append(html.escape(word))
        pos = m.end()
    out.append(html.escape(code[pos:]))
    return "".join(out)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "section"


def _inline(text: str) -> str:
    text = html.escape(text)
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    text = re.sub(r"!\[([^\]]*)\]\(([^)\s]+)\)", r'<img alt="\1" src="\2">', text)
    text = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", r'<a href="\2">\1</a>', text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<!\w)\*([^*]+)\*(?!\w)", r"<em>\1</em>", text)
    return text


def markdown_to_html(markdown: str) -> str:
    """Convert the supported markdown subset to an HTML fragment."""
    lines = markdown.splitlines()
    out: list[str] = []
    i = 0
    in_list: str | None = None

    def close_list() -> None:
        nonlocal in_list
        if in_list:
            out.append(f"</{in_list}>")
            in_list = None

    while i < len(lines):
        line = lines[i]
        fence = re.match(r"^```(\w*)\s*$", line)
        if fence:
            close_list()
            lang = fence.group(1)
            buf: list[str] = []
            i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                buf.append(lines[i])
                i += 1
            i += 1
            out.append(
                f'<pre><code class="language-{lang}">'
                f"{_highlight(chr(10).join(buf), lang)}</code></pre>"
            )
            continue
        heading = re.match(r"^(#{1,6})\s+(.*)$", line)
        if heading:
            close_list()
            level, text = len(heading.group(1)), heading.group(2).strip()
            out.append(f'<h{level} id="{_slug(text)}">{_inline(text)}</h{level}>')
            i += 1
            continue
        if (
            re.match(r"^\s*\|.*\|\s*$", line)
            and i + 1 < len(lines)
            and re.match(r"^\s*\|[\s:|-]+\|\s*$", lines[i + 1])
        ):
            close_list()

            def cells(row: str) -> list[str]:
                return [c.strip() for c in row.strip().strip("|").split("|")]

            head = cells(line)
            out.append(
                "<table><thead><tr>"
                + "".join(f"<th>{_inline(c)}</th>" for c in head)
                + "</tr></thead><tbody>"
            )
            i += 2
            while i < len(lines) and re.match(r"^\s*\|.*\|\s*$", lines[i]):
                out.append(
                    "<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in cells(lines[i])) + "</tr>"
                )
                i += 1
            out.append("</tbody></table>")
            continue
        item = re.match(r"^\s*[-*]\s+(.*)$", line)
        ordered = re.match(r"^\s*\d+[.)]\s+(.*)$", line)
        if item or ordered:
            kind = "ul" if item else "ol"
            if in_list != kind:
                close_list()
                out.append(f"<{kind}>")
                in_list = kind
            out.append(f"<li>{_inline((item or ordered).group(1))}</li>")  # type: ignore[union-attr]
            i += 1
            continue
        if line.startswith("> "):
            close_list()
            out.append(f"<blockquote>{_inline(line[2:])}</blockquote>")
            i += 1
            continue
        if re.match(r"^\s*(-{3,}|\*{3,})\s*$", line):
            close_list()
            out.append("<hr>")
            i += 1
            continue
        if not line.strip():
            close_list()
            i += 1
            continue
        close_list()
        para = [line.strip()]
        i += 1
        while (
            i < len(lines)
            and lines[i].strip()
            and not re.match(r"^(#{1,6}\s|```|[-*]\s|\d+[.)]\s|> )", lines[i])
        ):
            para.append(lines[i].strip())
            i += 1
        out.append(f"<p>{_inline(' '.join(para))}</p>")
    close_list()
    return "\n".join(out)


def _title_of(markdown: str, fallback: str) -> str:
    m = re.search(r"(?m)^#\s+(.+)$", markdown)
    return m.group(1).strip() if m else fallback


def _plain(markdown: str) -> str:
    text = re.sub(r"```.*?```", " ", markdown, flags=re.S)
    text = re.sub(r"[#>*|`\-]", " ", text)
    return re.sub(r"\s+", " ", text).strip()[:4000]


def _page(
    site: str,
    version: str,
    title: str,
    body: str,
    nav: list[tuple[str, str]],
    current: str,
    depth: int,
) -> str:
    root = "../" * depth
    links = "\n".join(
        f'<a href="{root}{url}"{" class=active" if url == current else ""}>{html.escape(label)}</a>'
        for label, url in nav
    )
    return f"""<!DOCTYPE html>
<html lang="en" data-theme="light"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)} · {html.escape(site)}</title>
<link rel="stylesheet" href="{root}assets/style.css"></head>
<body data-root="{root}" data-search-index="{root}search-index.json">
<nav><div class="brand">{html.escape(site)}</div>
<p>Build Anything. Connect Everything.</p>{links}</nav>
<main><header>
<input type="search" id="search" placeholder="Search docs..." aria-label="Search docs">
<select id="version" aria-label="Version (placeholder)">
<option selected>{html.escape(version)}</option>
<option disabled>older versions (placeholder)</option></select>
<button id="theme-toggle" type="button">Dark / light</button>
</header><div id="search-results"></div>
{body}
</main><script src="{root}assets/search.js"></script></body></html>
"""


# Community/policy pages that live at the repository root (next to the
# docs directory) rather than inside it. They are built into the site
# root so docs pages linking to e.g. ``../SECURITY.md`` resolve.
ROOT_PAGES = (
    "SECURITY.md",
    "SUPPORT.md",
    "CONTRIBUTING.md",
    "GOVERNANCE.md",
    "CODE_OF_CONDUCT.md",
)


def _abs_norm(path: Path) -> Path:
    return Path(os.path.normpath(path.absolute()))


def _rewrite_links(
    markdown: str,
    *,
    page_url: str,
    source_file: Path | None,
    docs_src: Path,
    root_dir: Path,
    root_page_names: set[str],
) -> str:
    """Rewrite relative markdown links to built-site URLs.

    Links are resolved against the source file's real location, then
    mapped into the site: docs pages keep their relative path, root
    community pages (``../SECURITY.md``) land at the site root, and a
    root ``LICENSE`` is copied verbatim. The emitted href is relative
    to the current page, so nested pages get the right ``../`` depth.
    Unmapped ``.md`` links keep the legacy ``.md`` -> ``.html`` rewrite.
    """
    docs_abs = _abs_norm(docs_src)
    root_abs = _abs_norm(root_dir)
    page_dir = posixpath.dirname(page_url) or "."

    def replace(match: re.Match[str]) -> str:
        target = match.group(1)
        if re.match(r"^(https?:|mailto:|data:|javascript:|#|/)", target):
            return match.group(0)
        path_part, hash_sep, anchor = target.partition("#")
        site_url: str | None = None
        if source_file is not None and path_part:
            resolved = _abs_norm(source_file.parent / path_part)
            if resolved.suffix == ".md" and resolved.is_relative_to(docs_abs):
                site_url = resolved.relative_to(docs_abs).with_suffix(".html").as_posix()
            elif resolved.parent == root_abs and resolved.name in root_page_names:
                site_url = Path(resolved.name).with_suffix(".html").as_posix()
            elif resolved == root_abs / "LICENSE":
                site_url = "LICENSE"
        if site_url is None:
            if path_part.endswith(".md"):
                return f"]({path_part[:-3]}.html{hash_sep}{anchor})"
            return match.group(0)
        href = posixpath.relpath(site_url, page_dir)
        return f"]({href}{hash_sep}{anchor})"

    return re.sub(r"\]\(([^)\s]+)\)", replace, markdown)


def build_docs(
    docs_dir: str | Path,
    out_dir: str | Path,
    *,
    site_name: str = "Spanstack",
    version: str = "0.18.0-alpha",
    packages_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Build the static docs site. Returns {pages, root_pages,
    api_pages, out_dir, search_index}. Relative ``.md`` links are
    rewritten to ``.html``; root community/policy pages next to the
    docs dir (see ``ROOT_PAGES``) are built into the site root."""
    src, out = Path(docs_dir), Path(out_dir)
    if not src.is_dir():
        raise FileNotFoundError(f"docs dir not found: {src}")
    root_dir = src.parent
    md_files = sorted(src.rglob("*.md"))
    pages: list[dict[str, Any]] = []
    for f in md_files:
        rel = f.relative_to(src)
        url = rel.with_suffix(".html").as_posix()
        text = f.read_text(encoding="utf-8")
        pages.append(
            {
                "source": str(rel),
                "source_file": f,
                "url": url,
                "title": _title_of(text, rel.stem),
                "markdown": text,
            }
        )
    root_pages: list[dict[str, Any]] = []
    for name in ROOT_PAGES:
        f = root_dir / name
        if f.is_file():
            text = f.read_text(encoding="utf-8")
            root_pages.append(
                {
                    "source": name,
                    "source_file": f,
                    "url": Path(name).with_suffix(".html").as_posix(),
                    "title": _title_of(text, Path(name).stem),
                    "markdown": text,
                }
            )
    root_page_names = {p["source"] for p in root_pages}
    api_pages: list[dict[str, Any]] = []
    if packages_dir is not None:
        for pkg, md in sorted(generate_api_reference(packages_dir).items()):
            api_pages.append(
                {
                    "source": f"api/{pkg}.md",
                    "url": f"api/{pkg}.html",
                    "title": f"API: {pkg}",
                    "markdown": md,
                }
            )
    all_pages = pages + root_pages + api_pages
    nav = [(p["title"], p["url"]) for p in all_pages]
    (out / "assets").mkdir(parents=True, exist_ok=True)
    (out / "assets" / "style.css").write_text(_CSS, encoding="utf-8")
    (out / "assets" / "search.js").write_text(_JS, encoding="utf-8")
    index = []
    for p in all_pages:
        body_md = _rewrite_links(
            p["markdown"],
            page_url=p["url"],
            source_file=p.get("source_file"),
            docs_src=src,
            root_dir=root_dir,
            root_page_names=root_page_names,
        )
        body = markdown_to_html(body_md)
        dest = out / p["url"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        depth = len(Path(p["url"]).parts) - 1
        dest.write_text(
            _page(site_name, version, p["title"], body, nav, p["url"], depth), encoding="utf-8"
        )
        index.append({"title": p["title"], "url": p["url"], "text": _plain(p["markdown"])})
    if not (out / "index.html").exists() and all_pages:
        first = all_pages[0]
        body = (
            "<h1>" + html.escape(site_name) + "</h1><p>Documentation index. "
            f'Start with <a href="{first["url"]}">{html.escape(first["title"])}</a>.</p>'
        )
        (out / "index.html").write_text(
            _page(site_name, version, site_name, body, nav, "index.html", 0), encoding="utf-8"
        )
        index.append({"title": site_name, "url": "index.html", "text": site_name})
    for asset in sorted(src.rglob("*")):
        if asset.is_file() and asset.suffix != ".md":
            dest = out / asset.relative_to(src)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(asset, dest)
    license_file = root_dir / "LICENSE"
    if root_pages and license_file.is_file():
        shutil.copyfile(license_file, out / "LICENSE")
    (out / "search-index.json").write_text(json.dumps(index, indent=2), encoding="utf-8")
    return {
        "out_dir": str(out),
        "pages": [p["url"] for p in pages],
        "root_pages": [p["url"] for p in root_pages],
        "api_pages": [p["url"] for p in api_pages],
        "search_index": str(out / "search-index.json"),
    }


def check_links(out_dir: str | Path) -> list[dict[str, str]]:
    """Broken internal link/anchor check over a built site."""
    out = Path(out_dir)
    broken: list[dict[str, str]] = []
    ids: dict[Path, set[str]] = {}
    html_files = sorted(out.rglob("*.html"))
    for f in html_files:
        ids[f.resolve()] = set(re.findall(r'id="([^"]+)"', f.read_text(encoding="utf-8")))
    for f in html_files:
        text = f.read_text(encoding="utf-8")
        for href in re.findall(r'(?:href|src)="([^"]+)"', text):
            if re.match(r"^(https?:|mailto:|data:|javascript:)", href):
                continue
            target, _, frag = href.partition("#")
            dest = (f.parent / target).resolve() if target else f.resolve()
            if target and not dest.exists():
                broken.append(
                    {
                        "page": str(f.relative_to(out)),
                        "href": href,
                        "problem": "target file missing",
                    }
                )
            elif frag and dest in ids and frag not in ids[dest]:
                broken.append(
                    {"page": str(f.relative_to(out)), "href": href, "problem": "anchor missing"}
                )
    return broken


def extract_code_examples(docs_dir: str | Path) -> list[dict[str, Any]]:
    """Fenced code blocks from markdown docs: {file, line, lang, code}."""
    src = Path(docs_dir)
    examples: list[dict[str, Any]] = []
    files = sorted(src.rglob("*.md")) if src.is_dir() else [src]
    for f in files:
        lines = f.read_text(encoding="utf-8").splitlines()
        i = 0
        while i < len(lines):
            m = re.match(r"^```(\w*)\s*$", lines[i])
            if m:
                start, buf = i + 1, []
                i += 1
                while i < len(lines) and not lines[i].startswith("```"):
                    buf.append(lines[i])
                    i += 1
                examples.append(
                    {
                        "file": str(f),
                        "line": start,
                        "lang": m.group(1) or "text",
                        "code": "\n".join(buf),
                    }
                )
            i += 1
    return examples


def check_code_examples(docs_dir: str | Path) -> list[dict[str, Any]]:
    """Syntax-check python examples (compile only, never executed)."""
    problems: list[dict[str, Any]] = []
    for ex in extract_code_examples(docs_dir):
        if ex["lang"] not in {"python", "py"}:
            continue
        try:
            compile(ex["code"], f"{ex['file']}:{ex['line']}", "exec")
        except SyntaxError as exc:
            problems.append(
                {
                    **{k: ex[k] for k in ("file", "line", "lang")},
                    "error": f"{exc.msg} (line {exc.lineno})",
                }
            )
    return problems


# --------------------------------------------------------------------------
# API reference via ast (no imports)
# --------------------------------------------------------------------------


def _signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    try:
        args = ast.unparse(node.args)
    except Exception:
        args = "..."
    ret = f" -> {ast.unparse(node.returns)}" if node.returns else ""
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    return f"{prefix} {node.name}({args}){ret}"


def _module_api(path: Path, module: str) -> list[dict[str, Any]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    items: list[dict[str, Any]] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith(
            "_"
        ):
            items.append(
                {
                    "kind": "function",
                    "name": node.name,
                    "signature": _signature(node),
                    "doc": ast.get_docstring(node) or "",
                }
            )
        elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            methods = [
                {"name": n.name, "signature": _signature(n), "doc": ast.get_docstring(n) or ""}
                for n in node.body
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                and not n.name.startswith("_")
            ]
            items.append(
                {
                    "kind": "class",
                    "name": node.name,
                    "signature": f"class {node.name}",
                    "doc": ast.get_docstring(node) or "",
                    "methods": methods,
                }
            )
    return items


def api_reference(packages_dir: str | Path) -> dict[str, Any]:
    """{package: {module: [items]}} for packages/*/src/**/*.py via ast."""
    root = Path(packages_dir)
    result: dict[str, Any] = {}
    for pkg in sorted(p for p in root.iterdir() if p.is_dir()):
        src = pkg / "src"
        if not src.is_dir():
            continue
        modules: dict[str, Any] = {}
        for py in sorted(src.rglob("*.py")):
            if "__pycache__" in py.parts:
                continue
            module = ".".join(py.relative_to(src).with_suffix("").parts)
            module = module.removesuffix(".__init__")
            try:
                items = _module_api(py, module)
            except SyntaxError:
                continue
            if items:
                modules[module] = items
        if modules:
            result[pkg.name] = modules
    return result


def generate_api_reference(packages_dir: str | Path) -> dict[str, str]:
    """{package: markdown} API reference pages from api_reference()."""
    pages: dict[str, str] = {}
    for pkg, modules in api_reference(packages_dir).items():
        lines = [
            f"# API reference: {pkg}",
            "",
            "Generated from docstrings/signatures via `ast` (source parsed, never imported).",
            "",
        ]
        for module, items in modules.items():
            lines += [f"## `{module}`", ""]
            for item in items:
                lines += [f"### `{item['name']}`", "", "```python", item["signature"], "```", ""]
                if item["doc"]:
                    lines += [item["doc"].strip(), ""]
                for method in item.get("methods", []):
                    lines += [
                        f"#### `{item['name']}.{method['name']}`",
                        "",
                        "```python",
                        method["signature"],
                        "```",
                        "",
                    ]
                    if method["doc"]:
                        lines += [method["doc"].strip(), ""]
        pages[pkg] = "\n".join(lines)
    return pages
