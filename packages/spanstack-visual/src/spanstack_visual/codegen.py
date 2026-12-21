# Code generation (Milestone 8): visual document -> real code.
#
# Targets: html (complete runnable site), react, next, vue, nuxt,
# angular, svelte.  Styling variants: css (default, all targets),
# tailwind + bootstrap (html and react; other targets report the
# styling as unsupported in the generation report and fall back to
# css).  ``component_per_file`` emits one file per custom component
# for react/vue; other targets expand custom components inline.
#
# Honest status: the html target is TESTED-RUNNABLE (served and
# exercised against a test API in the test suite).  Framework targets
# are golden-tested here and were compile-checked against a
# representative document (all component types, bindings, repeat,
# forms, custom components) with real toolchains: React/Vue via
# Vite + tsc/vue-tsc, Next/Nuxt production builds, SvelteKit build +
# svelte-check, Angular via ngc AOT (strictTemplates).  Generated
# output still needs the host project's scaffold (entry point,
# routing/module wiring, public assets).
#
# Manual-edit preservation: every generated file starts with a marker
# comment carrying the sha256 of the rest of the file.
# :func:`write_generated` refuses to overwrite a file whose current
# content no longer matches its marker (or that has no marker at all)
# unless ``force=True``; conflicts are reported per file.
#
# Data binding: ``bindings: {prop: {endpoint, jsonPath}}`` fetches
# JSON and renders the value at jsonPath into that prop; the special
# ``repeat`` binding repeats the node's first child per array item,
# substituting ``{{field}}`` placeholders.  Form ``events.submit``
# (or the form's endpoint/method props) posts JSON with an optional
# ``Authorization: Bearer`` token from ``localStorage["spanstack_token"]``.
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from spanstack_visual.components import expand_custom, is_custom_type
from spanstack_visual.errors import VisualError
from spanstack_visual.model import validate_project
from spanstack_visual.sanitize import (
    camel,
    escape_attr,
    escape_text,
    kebab,
    pascal,
    sanitize_class,
    sanitize_styles,
    sanitize_url,
    slugify,
)
from spanstack_visual.themes import theme_to_css_vars

TARGETS = ("html", "react", "next", "vue", "nuxt", "angular", "svelte")
STYLINGS = ("css", "tailwind", "bootstrap")
_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_.]*)\s*\}\}")
_MARKER_RE = re.compile(r"spanstack:generated sha256=([0-9a-f]{64})")

_ICONS = {
    "star": "★",
    "check": "✓",
    "arrow-right": "→",
    "heart": "♥",
    "home": "⌂",
    "settings": "⚙",
    "user": "👤",
    "search": "🔍",
}


# -- markers / writing -----------------------------------------------------------


def _comment(path: str, text: str) -> str:
    if path.endswith((".css",)):
        return f"/* {text} */"
    if path.endswith((".js", ".ts", ".tsx", ".jsx")):
        return f"// {text}"
    return f"<!-- {text} -->"


def add_marker(path: str, content: str) -> str:
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    marker = _comment(
        path,
        f"spanstack:generated sha256={digest} — edit with care; "
        "regeneration refuses to overwrite manual edits without force",
    )
    return f"{marker}\n{content}"


def _strip_marker(content: str) -> tuple[str | None, str]:
    first, _, rest = content.partition("\n")
    match = _MARKER_RE.search(first)
    if match:
        return match.group(1), rest
    return None, content


def write_generated(
    files: dict[str, str], out_dir: Path | str, force: bool = False
) -> dict[str, Any]:
    """Write generated files, preserving manual edits unless forced."""
    root = Path(out_dir)
    written: list[str] = []
    conflicts: list[str] = []
    unchanged: list[str] = []
    for relative in sorted(files):
        target = (root / relative).resolve()
        if root.resolve() not in target.parents and target != root.resolve():
            raise VisualError(f"generated path escapes output directory: {relative!r}")
        content = files[relative]
        if target.is_file() and not force:
            existing = target.read_text(encoding="utf-8", errors="replace")
            if existing == content:
                unchanged.append(relative)
                continue
            digest, body = _strip_marker(existing)
            if digest is None or hashlib.sha256(body.encode()).hexdigest() != digest:
                conflicts.append(relative)
                continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        written.append(relative)
    return {
        "written": written,
        "conflicts": conflicts,
        "unchanged": unchanged,
        "outputDir": str(root),
    }


# -- styling helpers ---------------------------------------------------------------

_BASE_CSS = """\
* { box-sizing: border-box; }
body { margin: 0; background: var(--color-background); color: var(--color-text);
  font-family: var(--font-body); line-height: 1.6; }
h1, h2, h3, h4, h5, h6 { font-family: var(--font-heading); line-height: 1.2; }
a { color: var(--color-primary); }
.ss-container { max-width: 72rem; margin: 0 auto; padding: 0 1rem; }
.ss-button { display: inline-block; padding: 0.625rem 1.25rem; border-radius: var(--radius-md);
  background: var(--color-primary); color: #fff; text-decoration: none; font-weight: 600;
  border: 1px solid transparent; cursor: pointer; }
.ss-button-secondary { background: var(--color-secondary); }
.ss-button-ghost { background: transparent; color: var(--color-primary);
  border-color: var(--color-border); }
.ss-badge { display: inline-block; padding: 0.125rem 0.625rem; border-radius: var(--radius-full);
  background: var(--color-accent); color: #fff; font-size: 0.8125rem; font-weight: 600; }
.ss-card { background: var(--color-surface); border: 1px solid var(--color-border);
  border-radius: var(--radius-lg); padding: 1.25rem; box-shadow: var(--shadow-sm); }
.ss-navbar { display: flex; align-items: center; gap: 1.5rem; padding: 1rem 1.5rem;
  background: var(--color-surface); border-bottom: 1px solid var(--color-border); }
.ss-navbar .ss-brand { font-family: var(--font-heading); font-weight: 700;
  color: var(--color-text); text-decoration: none; }
.ss-nav-links { display: flex; gap: 1rem; list-style: none; margin: 0; padding: 0; }
.ss-sidebar { background: var(--color-surface); border-right: 1px solid var(--color-border);
  padding: 1.5rem 1rem; min-width: 13rem; }
.ss-sidebar ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 0.5rem; }
.ss-breadcrumb ol { display: flex; gap: 0.5rem; list-style: none; margin: 0; padding: 0; }
.ss-tabs [role="tab"] { padding: 0.5rem 1rem; background: transparent; border: none;
  border-bottom: 2px solid transparent; color: var(--color-muted); cursor: pointer; }
.ss-tabs [role="tab"][aria-selected="true"] { color: var(--color-primary);
  border-bottom-color: var(--color-primary); }
.ss-pagination ul { display: flex; gap: 0.375rem; list-style: none; margin: 0; padding: 0; }
.ss-field { display: grid; gap: 0.375rem; margin-bottom: 1rem; }
.ss-field label { font-weight: 600; font-size: 0.875rem; }
.ss-input, .ss-textarea, .ss-select { padding: 0.625rem 0.75rem; width: 100%;
  border: 1px solid var(--color-border); border-radius: var(--radius-md);
  background: var(--color-surface); color: var(--color-text); font: inherit; }
.ss-alert { padding: 1rem 1.25rem; border-radius: var(--radius-md);
  border: 1px solid var(--color-accent); background: var(--color-surface); }
.ss-alert-success { border-color: var(--color-success); }
.ss-alert-warning { border-color: var(--color-warning); }
.ss-alert-danger { border-color: var(--color-danger); }
.ss-toast { padding: 0.75rem 1rem; border-radius: var(--radius-md);
  background: var(--color-text); color: var(--color-background); }
.ss-stat { background: var(--color-surface); border: 1px solid var(--color-border);
  border-radius: var(--radius-lg); padding: 1.25rem; }
.ss-stat-label { color: var(--color-muted); font-size: 0.875rem; }
.ss-stat-value { font-family: var(--font-heading); font-size: 2rem; font-weight: 700; }
.ss-table { border-collapse: collapse; width: 100%; }
.ss-table th, .ss-table td { border: 1px solid var(--color-border);
  padding: 0.5rem 0.75rem; text-align: left; }
.ss-chart-bars { display: flex; align-items: flex-end; gap: 0.5rem; height: 8rem; }
.ss-chart-bar { flex: 1; background: var(--color-primary);
  border-radius: var(--radius-sm) var(--radius-sm) 0 0; min-height: 0.25rem; }
.ss-divider { border: none; border-top: 1px solid var(--color-border); }
.ss-icon { display: inline-block; }
"""

_TAILWIND_COMPONENT = {
    "button": "inline-block px-5 py-2.5 rounded-xl bg-indigo-500 text-white font-semibold",
    "badge": "inline-block px-2.5 py-0.5 rounded-full bg-cyan-500 text-white text-sm font-semibold",
    "card": "bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 "
    "rounded-2xl p-5 shadow-sm",
    "input": "w-full px-3 py-2.5 border border-slate-300 rounded-xl",
    "textarea": "w-full px-3 py-2.5 border border-slate-300 rounded-xl",
    "select": "w-full px-3 py-2.5 border border-slate-300 rounded-xl",
    "navbar": "flex items-center gap-6 px-6 py-4 border-b border-slate-200",
    "alert": "p-4 rounded-xl border border-cyan-500",
    "stat": "border border-slate-200 rounded-2xl p-5",
    "table": "w-full border-collapse",
    "container": "max-w-6xl mx-auto px-4",
    "heading": "font-bold",
}
_BOOTSTRAP_COMPONENT = {
    "button": "btn btn-primary",
    "badge": "badge bg-primary",
    "card": "card p-3",
    "input": "form-control",
    "textarea": "form-control",
    "select": "form-select",
    "navbar": "navbar navbar-expand px-3",
    "alert": "alert alert-info",
    "table": "table",
    "container": "container",
    "checkbox": "form-check-input",
    "radio": "form-check-input",
    "switch": "form-check-input",
    "progress": "progress",
    "list": "list-group",
}
_SPACING_SCALE = {
    "0": "0",
    "0.25rem": "1",
    "0.5rem": "2",
    "0.75rem": "3",
    "1rem": "4",
    "1.25rem": "5",
    "1.5rem": "6",
    "2rem": "8",
    "2.5rem": "10",
    "3rem": "12",
    "4rem": "16",
    "5rem": "20",
}
_FONT_SCALE = {
    "0.75rem": "text-xs",
    "0.875rem": "text-sm",
    "1rem": "text-base",
    "1.125rem": "text-lg",
    "1.25rem": "text-xl",
    "1.5rem": "text-2xl",
    "2rem": "text-3xl",
    "3rem": "text-5xl",
}


def _tailwind_style_classes(
    styles: dict[str, str], theme: dict[str, Any]
) -> tuple[list[str], dict[str, str]]:
    classes: list[str] = []
    leftover: dict[str, str] = {}
    colors = (theme.get("tokens") or {}).get("colors") or {}
    for name, value in styles.items():
        mapped: str | None = None
        if name == "display" and value in ("flex", "grid", "block", "none"):
            mapped = value if value != "none" else "hidden"
        elif name == "flex-direction":
            mapped = {"row": "flex-row", "column": "flex-col"}.get(value)
        elif name == "align-items":
            mapped = {
                "center": "items-center",
                "flex-start": "items-start",
                "flex-end": "items-end",
                "stretch": "items-stretch",
            }.get(value)
        elif name == "justify-content":
            mapped = {
                "center": "justify-center",
                "space-between": "justify-between",
                "flex-start": "justify-start",
                "flex-end": "justify-end",
            }.get(value)
        elif name in ("gap", "padding", "margin") and value in _SPACING_SCALE:
            prefix = {"gap": "gap", "padding": "p", "margin": "m"}[name]
            mapped = f"{prefix}-{_SPACING_SCALE[value]}"
        elif name == "text-align" and value in ("left", "center", "right"):
            mapped = f"text-{value}"
        elif name == "font-size":
            mapped = _FONT_SCALE.get(value)
        elif name == "font-weight" and value in ("600", "700", "bold"):
            mapped = "font-semibold" if value == "600" else "font-bold"
        elif name in ("color", "background", "background-color"):
            var = re.fullmatch(r"var\(--color-([a-z0-9-]+)\)", value)
            hex_value = colors.get(var.group(1)) if var else value
            if hex_value and re.fullmatch(r"#[0-9a-fA-F]{3,8}", str(hex_value)):
                prefix = "text" if name == "color" else "bg"
                mapped = f"{prefix}-[{hex_value}]"
        elif name == "border-radius":
            mapped = {
                "0.375rem": "rounded-md",
                "0.75rem": "rounded-xl",
                "1rem": "rounded-2xl",
                "999px": "rounded-full",
            }.get(value)
        if mapped:
            classes.append(mapped)
        else:
            leftover[name] = value
    return classes, leftover


def _bootstrap_style_classes(styles: dict[str, str]) -> tuple[list[str], dict[str, str]]:
    classes: list[str] = []
    leftover: dict[str, str] = {}
    for name, value in styles.items():
        mapped: str | None = None
        if name == "display" and value in ("flex", "block", "none"):
            mapped = {"flex": "d-flex", "block": "d-block", "none": "d-none"}[value]
        elif name == "text-align" and value in ("left", "center", "right"):
            mapped = (
                f"text-{'start' if value == 'left' else 'end' if value == 'right' else 'center'}"
            )
        elif name in ("gap", "padding", "margin") and value in _SPACING_SCALE:
            prefix = {"gap": "gap", "padding": "p", "margin": "m"}[name]
            step = min(5, int(_SPACING_SCALE[value]))
            mapped = f"{prefix}-{step}"
        elif name == "font-weight" and value in ("600", "700", "bold"):
            mapped = "fw-semibold" if value == "600" else "fw-bold"
        if mapped:
            classes.append(mapped)
        else:
            leftover[name] = value
    return classes, leftover


# -- renderer ---------------------------------------------------------------------


def _angular_literal_braces(escaped: str) -> str:
    """Keep literal {{ }} inert in Angular templates.

    Angular decodes HTML entities before parsing interpolation, so
    &#123; does not help; emit string-literal interpolations instead.
    A lone { also starts an ICU message, so escape every brace.
    """
    return (
        escaped.replace("{", "\x00")
        .replace("}", "\x01")
        .replace("\x00", "{{ '{' }}")
        .replace("\x01", "{{ '}' }}")
    )


class _Renderer:
    """Render one page tree to a dialect (html/jsx/vue/angular/svelte)."""

    def __init__(
        self,
        project: dict[str, Any],
        dialect: str,
        styling: str,
        report: dict[str, Any],
        *,
        component_per_file: bool = False,
    ) -> None:
        self.project = project
        self.dialect = dialect
        self.styling = styling
        self.report = report
        self.component_per_file = component_per_file
        self.definitions = {c["id"]: c for c in project.get("components") or []}
        self.node_css: dict[str, dict[str, str]] = {}
        self.responsive_css: dict[str, dict[str, dict[str, str]]] = {}
        self.bindings: list[dict[str, Any]] = []  # {var, endpoint, jsonPath, repeat}
        self.used_custom: set[str] = set()
        self.has_form = False
        self._binding_vars: dict[str, str] = {}

    # dialect primitives ------------------------------------------------------
    @property
    def jsx(self) -> bool:
        return self.dialect == "jsx"

    def cls_attr(self) -> str:
        return "className" if self.jsx else "class"

    def text(self, value: Any, placeholder: str | None = None) -> str:
        """Escape text; substitute {{field}} when in a placeholder mode."""
        raw = "" if value is None else str(value)
        if placeholder and _PLACEHOLDER_RE.search(raw):
            parts: list[str] = []
            pos = 0
            for match in _PLACEHOLDER_RE.finditer(raw):
                parts.append(self._plain_text(raw[pos : match.start()]))
                field = match.group(1)
                if self.jsx or self.dialect == "svelte":
                    parts.append("{" + f"{placeholder}.{field}" + "}")
                else:  # vue / angular interpolation
                    parts.append("{{ " + f"{placeholder}.{field}" + " }}")
                pos = match.end()
            parts.append(self._plain_text(raw[pos:]))
            return "".join(parts)
        return self._plain_text(raw)

    def _plain_text(self, raw: str) -> str:
        if self.jsx:
            if any(ch in raw for ch in "{}<>"):
                # JS string literal; \u003c keeps </script> out of the source.
                literal = json.dumps(raw).replace("<", "\\u003c").replace(">", "\\u003e")
                return "{" + literal + "}"
            return escape_text(raw)
        escaped = escape_text(raw)
        if self.dialect in ("vue", "svelte"):
            escaped = escaped.replace("{", "&#123;").replace("}", "&#125;")
        elif self.dialect == "angular":
            escaped = _angular_literal_braces(escaped)
        return escaped

    def attr(self, name: str, value: Any) -> str:
        if self.jsx:
            name = {"class": "className", "for": "htmlFor"}.get(name, name)
        escaped = escape_attr(value)
        if self.dialect in ("vue", "svelte"):
            # {{...}} / {...} in an attribute would be parsed as a
            # template expression; the document value is literal text.
            escaped = escaped.replace("{", "&#123;").replace("}", "&#125;")
        elif self.dialect == "angular":
            escaped = _angular_literal_braces(escaped)
        return f' {name}="{escaped}"'

    def url_attr(self, name: str, value: Any) -> str:
        return self.attr(name, sanitize_url(value))

    def style_attr(self, styles: dict[str, str]) -> str:
        if not styles:
            return ""
        if self.jsx:
            pairs = ", ".join(
                f"{camel(name)}: {json.dumps(value)}" for name, value in styles.items()
            )
            return " style={{" + pairs + "}}"
        declarations = "; ".join(f"{name}: {value}" for name, value in styles.items())
        return self.attr("style", declarations)

    def classes(
        self, node: dict[str, Any], extra_styles: dict[str, str] | None = None
    ) -> tuple[str, str]:
        """Return (class attribute, style attribute) for a node."""
        type_ = str(node.get("type"))
        styles = {**sanitize_styles(extra_styles or {}), **sanitize_styles(node.get("styles"))}
        responsive = node.get("responsive") or {}
        if self.styling == "css":
            names = [f"ss-{sanitize_class(type_)}"]
            variant = (node.get("props") or {}).get("variant")
            if variant and type_ in ("button", "alert"):
                names.append(f"ss-{type_}-{sanitize_class(str(variant))}")
            if styles or any(responsive.get(bp) for bp in ("tablet", "mobile")):
                node_class = f"ss-node-{sanitize_class(str(node.get('id')))}"
                names.append(node_class)
                if styles:
                    self.node_css[node_class] = styles
                cleaned = {bp: sanitize_styles(responsive.get(bp)) for bp in ("tablet", "mobile")}
                if any(cleaned.values()):
                    self.responsive_css[node_class] = cleaned
            return self.attr("class", " ".join(names)), ""
        # tailwind / bootstrap: map what we can, inline the rest.
        if self.styling == "tailwind":
            names = _TAILWIND_COMPONENT.get(type_, "").split()
            mapped, leftover = _tailwind_style_classes(styles, self.project.get("theme") or {})
        else:
            names = _BOOTSTRAP_COMPONENT.get(type_, "").split()
            if type_ == "button":
                variant = str((node.get("props") or {}).get("variant") or "primary")
                names = [
                    "btn",
                    f"btn-{variant if variant in ('primary', 'secondary') else 'outline-primary'}",
                ]
            if type_ == "alert":
                variant = str((node.get("props") or {}).get("variant") or "info")
                names = ["alert", f"alert-{variant}"]
            mapped, leftover = _bootstrap_style_classes(styles)
        names.extend(mapped)
        if leftover:
            self.report["warnings"].append(
                f"{self.styling}: inline styles kept for node {node.get('id')} "
                f"({', '.join(sorted(leftover))})"
            )
        class_attr = self.attr("class", " ".join(names)) if names else ""
        return class_attr, self.style_attr(leftover)

    def unsupported(self, feature: str) -> None:
        entry = f"{feature} (target: {self.report['target']})"
        if entry not in self.report["unsupported"]:
            self.report["unsupported"].append(entry)

    # bindings ------------------------------------------------------------------
    def binding_var(self, node: dict[str, Any], prop: str, binding: dict[str, Any]) -> str:
        key = f"{node.get('id')}:{prop}"
        if key not in self._binding_vars:
            var = "bound_" + re.sub(r"[^a-zA-Z0-9_]", "_", f"{node.get('id')}_{prop}")
            self._binding_vars[key] = var
            self.bindings.append(
                {
                    "var": var,
                    "endpoint": sanitize_url(binding.get("endpoint")),
                    "jsonPath": str(binding.get("jsonPath") or ""),
                    "repeat": prop == "repeat",
                }
            )
        return self._binding_vars[key]

    def bound_text(
        self, node: dict[str, Any], prop: str, fallback: Any, placeholder: str | None = None
    ) -> str:
        binding = (node.get("bindings") or {}).get(prop)
        if isinstance(binding, dict) and self.dialect != "html":
            var = self.binding_var(node, prop, binding)
            if self.jsx or self.dialect == "svelte":
                return "{" + var + "}"
            return "{{ " + var + " }}"
        return self.text(fallback, placeholder)

    def binding_attrs(self, node: dict[str, Any]) -> str:
        """HTML data-* attributes the generated app.js consumes."""
        if self.dialect != "html":
            return ""
        attrs = ""
        for prop, binding in (node.get("bindings") or {}).items():
            if not isinstance(binding, dict):
                continue
            if prop == "repeat":
                attrs += self.attr("data-bind-repeat", sanitize_url(binding.get("endpoint")))
                attrs += self.attr("data-bind-path", str(binding.get("jsonPath") or ""))
            else:
                attrs += self.attr("data-bind-endpoint", sanitize_url(binding.get("endpoint")))
                attrs += self.attr("data-bind-path", str(binding.get("jsonPath") or ""))
                attrs += self.attr("data-bind-target", prop)
        return attrs

    # main dispatch ---------------------------------------------------------------
    def render(self, node: dict[str, Any], indent: int = 0, placeholder: str | None = None) -> str:
        if node.get("hidden"):
            return ""
        type_ = str(node.get("type"))
        if is_custom_type(type_):
            return self._render_custom(node, indent, placeholder)
        handler = getattr(self, f"_node_{type_.replace('-', '_')}", None)
        if handler is None:
            self.unsupported(f"component type {type_!r} rendered as generic div")
            return self._element(
                node,
                "div",
                self._children(node, indent, placeholder),
                indent,
                placeholder=placeholder,
            )
        return handler(node, indent, placeholder)

    def _children(self, node: dict[str, Any], indent: int, placeholder: str | None = None) -> str:
        return "".join(
            self.render(child, indent + 1, placeholder) for child in node.get("children") or []
        )

    def _element(
        self,
        node: dict[str, Any],
        tag: str,
        inner: str,
        indent: int,
        *,
        extra_styles: dict[str, str] | None = None,
        extra_attrs: str = "",
        placeholder: str | None = None,
        bindings: bool = True,
    ) -> str:
        pad = "  " * indent
        class_attr, style_attr = self.classes(node, extra_styles)
        attrs = class_attr + style_attr + extra_attrs
        if bindings:
            attrs += self.binding_attrs(node)
        if inner.strip():
            return f"{pad}<{tag}{attrs}>\n{inner}{pad}</{tag}>\n"
        return f"{pad}<{tag}{attrs}></{tag}>\n"

    def _void(self, node: dict[str, Any], tag: str, indent: int, extra_attrs: str = "") -> str:
        pad = "  " * indent
        class_attr, style_attr = self.classes(node)
        attrs = class_attr + style_attr + extra_attrs + self.binding_attrs(node)
        closing = " />" if self.jsx or self.dialect in ("vue", "svelte") else ">"
        return f"{pad}<{tag}{attrs}{closing}\n"

    def _render_custom(self, node: dict[str, Any], indent: int, placeholder: str | None) -> str:
        component_id = str(node.get("type"))[len("custom:") :]
        if self.component_per_file and self.dialect in ("jsx", "vue"):
            self.used_custom.add(component_id)
            name = pascal(self.definitions.get(component_id, {}).get("name") or component_id)
            pad = "  " * indent

            def prop_attr(key: str, value: Any) -> str:
                if isinstance(value, str):
                    return self.attr(camel(key) if self.jsx else kebab(key), value)
                if self.jsx:
                    return f" {camel(key)}={{{json.dumps(value)}}}"
                return f' :{kebab(key)}="{escape_attr(json.dumps(value))}"'

            props = "".join(
                prop_attr(str(key), value) for key, value in (node.get("props") or {}).items()
            )
            inner = self._children(node, indent, placeholder)
            if inner.strip():
                return f"{pad}<{name}{props}>\n{inner}{pad}</{name}>\n"
            return f"{pad}<{name}{props} />\n" if self.jsx else f"{pad}<{name}{props}></{name}>\n"
        expanded = expand_custom(node, self.definitions)
        return self.render(expanded, indent, placeholder)


# -- per-component node handlers (attached to _Renderer below) ---------------------


def _props(node: dict[str, Any]) -> dict[str, Any]:
    return node.get("props") or {}


def _layout_styles(node: dict[str, Any]) -> dict[str, str]:
    props = _props(node)
    type_ = node.get("type")
    if type_ == "container":
        return {"max-width": str(props.get("maxWidth") or "72rem")}
    if type_ in ("grid", "columns"):
        count = props.get("columns") or props.get("count") or 3
        return {
            "display": "grid",
            "grid-template-columns": f"repeat({int(count)}, 1fr)",
            "gap": str(props.get("gap") or "1rem"),
        }
    if type_ == "flex":
        return {
            "display": "flex",
            "flex-direction": str(props.get("direction") or "row"),
            "gap": str(props.get("gap") or "1rem"),
            "align-items": str(props.get("align") or "stretch"),
            "justify-content": str(props.get("justify") or "flex-start"),
        }
    if type_ == "spacer":
        return {"height": str(props.get("height") or "2rem")}
    return {}


def _h_section(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    return self._element(node, "section", self._children(node, indent, ph), indent)


def _h_container(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    return self._element(
        node, "div", self._children(node, indent, ph), indent, extra_styles=_layout_styles(node)
    )


def _h_grid(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    return self._element(
        node, "div", self._children(node, indent, ph), indent, extra_styles=_layout_styles(node)
    )


_h_columns = _h_grid


def _h_flex(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    return self._element(
        node, "div", self._children(node, indent, ph), indent, extra_styles=_layout_styles(node)
    )


def _h_divider(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    return self._void(node, "hr", indent)


def _h_spacer(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    pad = "  " * indent
    class_attr, style_attr = self.classes(node, _layout_styles(node))
    return f'{pad}<div{class_attr}{style_attr} aria-hidden="true"></div>\n'


def _h_heading(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    level = _props(node).get("level") or 2
    level = min(6, max(1, int(level))) if str(level).isdigit() else 2
    pad = "  " * indent
    class_attr, style_attr = self.classes(node)
    inner = self.bound_text(node, "text", _props(node).get("text"), ph)
    return f"{pad}<h{level}{class_attr}{style_attr}{self.binding_attrs(node)}>{inner}</h{level}>\n"


def _h_text(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    pad = "  " * indent
    class_attr, style_attr = self.classes(node)
    inner = self.bound_text(node, "text", _props(node).get("text"), ph)
    return f"{pad}<p{class_attr}{style_attr}{self.binding_attrs(node)}>{inner}</p>\n"


def _h_image(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    props = _props(node)
    attrs = self.url_attr("src", props.get("src")) + self.attr("alt", props.get("alt") or "")
    return self._void(node, "img", indent, attrs)


def _h_video(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    props = _props(node)
    pad = "  " * indent
    class_attr, style_attr = self.classes(node)
    attrs = self.url_attr("src", props.get("src"))
    if props.get("poster"):
        attrs += self.url_attr("poster", props.get("poster"))
    if props.get("controls", True):
        attrs += " controls" if not self.jsx else " controls={true}"
    return f"{pad}<video{class_attr}{style_attr}{attrs}></video>\n"


def _h_icon(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    name = str(_props(node).get("name") or "star")
    pad = "  " * indent
    class_attr, style_attr = self.classes(node)
    glyph = _ICONS.get(name, "•")
    return (
        f"{pad}<span{class_attr}{style_attr}{self.attr('data-icon', name)} "
        f'aria-hidden="true">{glyph}</span>\n'
    )


def _h_button(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    props = _props(node)
    pad = "  " * indent
    class_attr, style_attr = self.classes(node)
    inner = self.bound_text(node, "text", props.get("text"), ph)
    return (
        f"{pad}<a{class_attr}{style_attr}{self.url_attr('href', props.get('href'))}"
        f"{self.binding_attrs(node)}>{inner}</a>\n"
    )


def _h_link(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    return _h_button(self, node, indent, ph)


def _h_badge(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    pad = "  " * indent
    class_attr, style_attr = self.classes(node)
    inner = self.bound_text(node, "text", _props(node).get("text"), ph)
    return f"{pad}<span{class_attr}{style_attr}{self.binding_attrs(node)}>{inner}</span>\n"


def _h_card(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    props = _props(node)
    pad = "  " * (indent + 1)
    inner = ""
    if props.get("title"):
        inner += (
            f"{pad}<h3{self.binding_attrs(node)}>"
            f"{self.bound_text(node, 'title', props.get('title'), ph)}</h3>\n"
        )
    if props.get("text"):
        inner += f"{pad}<p>{self.bound_text(node, 'text', props.get('text'), ph)}</p>\n"
    inner += self._children(node, indent, ph)
    return self._element(node, "article", inner, indent, bindings=False)


def _repeat_binding(node: dict[str, Any]) -> dict[str, Any] | None:
    binding = (node.get("bindings") or {}).get("repeat")
    return binding if isinstance(binding, dict) else None


def _h_list(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    props = _props(node)
    tag = "ol" if props.get("ordered") else "ul"
    pad = "  " * (indent + 1)
    children = node.get("children") or []
    repeat = _repeat_binding(node)
    inner = ""
    if repeat is not None and children:
        template = children[0]
        if self.dialect == "html":
            rendered = self.render(template, indent + 1, ph)
            # Mark the template element for app.js cloning.
            rendered = rendered.replace(">", " data-bind-template>", 1)
            inner = rendered
        else:
            var = self.binding_var(node, "repeat", repeat)
            body = self.render(template, indent + 2, "item")
            if self.jsx:
                inner = (
                    f"{pad}{{{var}.map((item: any, index: number) => (\n"
                    f"{'  ' * (indent + 2)}<li key={{index}}>\n{body}"
                    + f"{'  ' * (indent + 2)}</li>\n{pad}"
                    + "))}\n"
                )
            elif self.dialect in ("vue", "angular"):
                directive = (
                    f' v-for="(item, index) in {var}" :key="index"'
                    if self.dialect == "vue"
                    else f' *ngFor="let item of {var}"'
                )
                inner = f"{pad}<li{directive}>\n{body}{pad}</li>\n"
            else:  # svelte
                inner = (
                    f"{pad}{{#each {var} as item}}\n{pad}  <li>\n{body}"
                    f"{pad}  </li>\n{pad}{{/each}}\n"
                )
    else:
        for item in props.get("items") or []:
            label = item.get("label") if isinstance(item, dict) else item
            inner += f"{pad}<li>{self.text(label, ph)}</li>\n"
        inner += self._children(node, indent, ph)
    return self._element(node, tag, inner, indent)


def _h_table(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    props = _props(node)
    pad = "  " * (indent + 1)
    inner = ""
    headers = props.get("headers") or []
    if headers:
        cells = "".join(f"<th>{self.text(h, ph)}</th>" for h in headers)
        inner += f"{pad}<thead><tr>{cells}</tr></thead>\n"
    rows = ""
    for row in props.get("rows") or []:
        cells = "".join(f"<td>{self.text(cell, ph)}</td>" for cell in row)
        rows += f"{pad}  <tr>{cells}</tr>\n"
    if rows:
        inner += f"{pad}<tbody>\n{rows}{pad}</tbody>\n"
    return self._element(node, "table", inner, indent)


def _nav_links(self: _Renderer, links: Any, indent: int, ph: str | None) -> str:
    pad = "  " * indent
    items = ""
    for link in links or []:
        if isinstance(link, dict):
            label, href = link.get("label"), link.get("href")
        else:
            label, href = link, "#"
        items += f"{pad}  <li><a{self.url_attr('href', href)}>{self.text(label, ph)}</a></li>\n"
    return f"{pad}<ul{self.attr('class', 'ss-nav-links')}>\n{items}{pad}</ul>\n"


def _h_navbar(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    props = _props(node)
    pad = "  " * (indent + 1)
    inner = (
        f"{pad}<a{self.attr('class', 'ss-brand')}{self.url_attr('href', '/')}>"
        f"{self.text(props.get('brand'), ph)}</a>\n"
    )
    inner += _nav_links(self, props.get("links"), indent + 1, ph)
    inner += self._children(node, indent, ph)
    return self._element(node, "nav", inner, indent)


def _h_sidebar(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    inner = _nav_links(self, _props(node).get("links"), indent + 1, ph)
    inner += self._children(node, indent, ph)
    return self._element(node, "aside", inner, indent)


def _h_breadcrumb(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    pad = "  " * (indent + 1)
    items = ""
    for item in _props(node).get("items") or []:
        label = item.get("label") if isinstance(item, dict) else item
        href = item.get("href") if isinstance(item, dict) else "#"
        items += f"{pad}  <li><a{self.url_attr('href', href)}>{self.text(label, ph)}</a></li>\n"
    inner = f"{pad}<ol>\n{items}{pad}</ol>\n"
    return self._element(node, "nav", inner, indent, extra_attrs=' aria-label="breadcrumb"')


def _h_tabs(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    if self.dialect != "html":
        self.unsupported(
            "tabs: interactive switching needs framework state; static panels generated"
        )
    pad = "  " * (indent + 1)
    tabs = _props(node).get("tabs") or []
    buttons = ""
    panels = ""
    for index, tab in enumerate(tabs):
        label = tab.get("label") if isinstance(tab, dict) else tab
        body = tab.get("text") if isinstance(tab, dict) else ""
        selected = "true" if index == 0 else "false"
        buttons += (
            f'{pad}  <button role="tab" aria-selected="{selected}" '
            f'data-tab="{index}">{self.text(label, ph)}</button>\n'
        )
        hidden = "" if index == 0 else " hidden"
        panels += (
            f'{pad}<div role="tabpanel" data-panel="{index}"{hidden}>{self.text(body, ph)}</div>\n'
        )
    inner = f'{pad}<div role="tablist">\n{buttons}{pad}</div>\n{panels}'
    inner += self._children(node, indent, ph)
    return self._element(node, "div", inner, indent, extra_attrs=" data-spanstack-tabs")


def _h_pagination(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    props = _props(node)
    pages = int(props.get("pages") or 1)
    current = int(props.get("current") or 1)
    pad = "  " * (indent + 1)
    items = ""
    for page in range(1, pages + 1):
        aria = ' aria-current="page"' if page == current else ""
        items += f'{pad}  <li><a href="?page={page}"{aria}>{page}</a></li>\n'
    inner = f"{pad}<ul>\n{items}{pad}</ul>\n"
    return self._element(node, "nav", inner, indent, extra_attrs=' aria-label="pagination"')


def _form_target(node: dict[str, Any]) -> tuple[str, str]:
    props = _props(node)
    event = (node.get("events") or {}).get("submit") or {}
    endpoint = sanitize_url(event.get("endpoint") or props.get("endpoint") or "/api/submit")
    method = str(event.get("method") or props.get("method") or "POST").upper()
    return endpoint, method if method in _METHODS else "POST"


def _h_form(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    self.has_form = True
    endpoint, method = _form_target(node)
    if self.dialect == "html":
        attrs = (
            self.attr("data-spanstack-form", "")
            + self.attr("data-endpoint", endpoint)
            + self.attr("data-method", method)
        )
    elif self.jsx:
        attrs = (
            " onSubmit={(event) => submitForm(event, "
            f"{json.dumps(endpoint)}, {json.dumps(method)})}}"
        )
    elif self.dialect in ("vue", "nuxt"):
        attrs = (
            f' @submit.prevent="submitForm($event, '
            f'{escape_attr(json.dumps(endpoint))}, {escape_attr(json.dumps(method))})"'
        )
    elif self.dialect == "svelte":
        attrs = (
            f" onsubmit={{(event) => submitForm(event, "
            f"{json.dumps(endpoint)}, {json.dumps(method)})}}"
        )
    else:  # angular
        attrs = (
            f' (ngSubmit)="submitForm({escape_attr(json.dumps(endpoint))}, '
            f'{escape_attr(json.dumps(method))})"'
        )
    inner = self._children(node, indent, ph)
    if not any(child.get("type") == "submit" for child in node.get("children") or []):
        pad = "  " * (indent + 1)
        class_attr, _ = self.classes({"type": "button", "props": {}, "styles": {}})
        inner += (
            f'{pad}<button type="submit"{class_attr}>'
            f"{self.text(_props(node).get('submitText') or 'Submit', ph)}</button>\n"
        )
    return self._element(node, "form", inner, indent, extra_attrs=attrs)


def _field(self: _Renderer, node: dict, indent: int, control: str) -> str:
    props = _props(node)
    pad = "  " * indent
    inner_pad = "  " * (indent + 1)
    field_id = f"field-{sanitize_class(str(props.get('name') or node.get('id')))}"
    label = ""
    if props.get("label"):
        label = (
            f"{inner_pad}<label{self.attr('for', field_id)}>"
            f"{self.text(props.get('label'))}</label>\n"
        )
    return f"{pad}<div{self.attr('class', 'ss-field')}>\n{label}{inner_pad}{control}\n{pad}</div>\n"


def _input_attrs(self: _Renderer, node: dict, input_type: str) -> str:
    props = _props(node)
    name = str(props.get("name") or "field")
    attrs = (
        self.attr("id", f"field-{sanitize_class(name)}")
        + self.attr("name", name)
        + self.attr("type", input_type)
    )
    if props.get("placeholder"):
        attrs += self.attr("placeholder", props.get("placeholder"))
    if props.get("required"):
        attrs += " required" if not self.jsx else " required={true}"
    if input_type == "file" and props.get("accept"):
        attrs += self.attr("accept", props.get("accept"))
    return attrs


def _h_input(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    input_type = str(_props(node).get("inputType") or "text")
    if input_type not in ("text", "email", "password", "number", "tel", "url"):
        input_type = "text"
    class_attr, style_attr = self.classes(node)
    control = f"<input{class_attr}{style_attr}{_input_attrs(self, node, input_type)}"
    control += " />" if self.jsx or self.dialect in ("vue", "svelte") else ">"
    return _field(self, node, indent, control)


def _h_date(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    class_attr, style_attr = self.classes(node)
    control = f"<input{class_attr}{style_attr}{_input_attrs(self, node, 'date')}"
    control += " />" if self.jsx or self.dialect in ("vue", "svelte") else ">"
    return _field(self, node, indent, control)


def _h_file(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    class_attr, style_attr = self.classes(node)
    control = f"<input{class_attr}{style_attr}{_input_attrs(self, node, 'file')}"
    control += " />" if self.jsx or self.dialect in ("vue", "svelte") else ">"
    return _field(self, node, indent, control)


def _h_textarea(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    props = _props(node)
    class_attr, style_attr = self.classes(node)
    attrs = _input_attrs(self, node, "text").replace(' type="text"', "")
    rows = int(props.get("rows") or 4)
    rows_attr = f" rows={{{rows}}}" if self.jsx else f' rows="{rows}"'
    control = f"<textarea{class_attr}{style_attr}{attrs}{rows_attr}></textarea>"
    return _field(self, node, indent, control)


def _h_select(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    props = _props(node)
    class_attr, style_attr = self.classes(node)
    attrs = _input_attrs(self, node, "text").replace(' type="text"', "")
    options = ""
    for option in props.get("options") or []:
        label = option.get("label") if isinstance(option, dict) else option
        value = option.get("value") if isinstance(option, dict) else option
        options += f"<option{self.attr('value', value)}>{self.text(label, ph)}</option>"
    control = f"<select{class_attr}{style_attr}{attrs}>{options}</select>"
    return _field(self, node, indent, control)


def _check_control(
    self: _Renderer,
    node: dict,
    input_type: str,
    label: Any,
    value: Any = None,
    role: str | None = None,
) -> str:
    props = _props(node)
    name = str(props.get("name") or "field")
    class_attr, style_attr = self.classes(node)
    attrs = self.attr("name", name) + self.attr("type", input_type)
    if value is not None:
        attrs += self.attr("value", value)
    if role:
        attrs += self.attr("role", role)
    if props.get("checked") and value is None:
        attrs += " defaultChecked={true}" if self.jsx else " checked"
    control = f"<input{class_attr}{style_attr}{attrs}"
    control += " />" if self.jsx or self.dialect in ("vue", "svelte") else ">"
    return f"<label>{control} {self.text(label)}</label>"


def _h_checkbox(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    pad = "  " * indent
    return f"{pad}{_check_control(self, node, 'checkbox', _props(node).get('label'))}\n"


def _h_switch(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    pad = "  " * indent
    control = _check_control(self, node, "checkbox", _props(node).get("label"), role="switch")
    return f"{pad}{control}\n"


def _h_radio(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    props = _props(node)
    pad = "  " * indent
    inner = ""
    if props.get("label"):
        inner += f"{pad}  <legend>{self.text(props.get('label'))}</legend>\n"
    for option in props.get("options") or []:
        label = option.get("label") if isinstance(option, dict) else option
        value = option.get("value") if isinstance(option, dict) else option
        inner += f"{pad}  {_check_control(self, node, 'radio', label, value)}\n"
    return f"{pad}<fieldset>\n{inner}{pad}</fieldset>\n"


def _h_submit(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    pad = "  " * indent
    class_attr, style_attr = self.classes({"type": "button", "props": {}, "styles": {}})
    return (
        f'{pad}<button type="submit"{class_attr}{style_attr}>'
        f"{self.text(_props(node).get('text') or 'Submit', ph)}</button>\n"
    )


def _h_alert(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    pad = "  " * indent
    class_attr, style_attr = self.classes(node)
    inner = self.bound_text(node, "text", _props(node).get("text"), ph)
    return (
        f'{pad}<div{class_attr}{style_attr} role="alert"{self.binding_attrs(node)}>{inner}</div>\n'
    )


def _h_modal(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    if self.dialect != "html":
        self.unsupported("modal: open/close state needs framework wiring; dialog markup generated")
    props = _props(node)
    pad = "  " * indent
    dialog_id = f"dialog-{sanitize_class(str(node.get('id')))}"
    button_class, _ = self.classes({"type": "button", "props": {}, "styles": {}})
    inner_pad = "  " * (indent + 1)
    inner = ""
    if props.get("title"):
        inner += f"{inner_pad}<h3>{self.text(props.get('title'), ph)}</h3>\n"
    if props.get("text"):
        inner += f"{inner_pad}<p>{self.text(props.get('text'), ph)}</p>\n"
    inner += self._children(node, indent, ph)
    open_attr = self.attr("data-open-dialog", dialog_id) if self.dialect == "html" else ""
    return (
        f"{pad}<div>\n{inner_pad}<button{button_class}{open_attr}>"
        f"{self.text(props.get('openText') or 'Open dialog', ph)}</button>\n"
        f"{inner_pad}<dialog{self.attr('id', dialog_id)}>\n{inner}"
        f"{inner_pad}</dialog>\n{pad}</div>\n"
    )


def _h_toast(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    pad = "  " * indent
    class_attr, style_attr = self.classes(node)
    inner = self.bound_text(node, "text", _props(node).get("text"), ph)
    return (
        f'{pad}<div{class_attr}{style_attr} role="status"{self.binding_attrs(node)}>{inner}</div>\n'
    )


def _h_progress(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    props = _props(node)
    value = max(0, min(100, int(props.get("value") or 0)))
    pad = "  " * indent
    class_attr, style_attr = self.classes(node)
    label = self.text(props.get("label") or "Progress", ph)
    return (
        f"{pad}<div{class_attr}{style_attr}><label>{label} "
        f'<progress value="{value}" max="100">{value}%</progress></label></div>\n'
    )


def _h_stat(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    props = _props(node)
    pad = "  " * (indent + 1)
    label = self.text(props.get("label"), ph)
    inner = f"{pad}<div{self.attr('class', 'ss-stat-label')}>{label}</div>\n"
    value = self.bound_text(node, "value", props.get("value"), ph)
    inner += (
        f"{pad}<div{self.attr('class', 'ss-stat-value')}{self.binding_attrs(node)}>{value}</div>\n"
    )
    if props.get("hint"):
        inner += f"{pad}<div>{self.text(props.get('hint'), ph)}</div>\n"
    return self._element(node, "div", inner, indent, bindings=False)


def _h_chart(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    self.unsupported("chart: rendered as static bars; wire a chart library for interactivity")
    props = _props(node)
    data = [item for item in props.get("data") or [] if isinstance(item, dict)]
    peak = max([float(item.get("value") or 0) for item in data] + [1.0])
    pad = "  " * (indent + 1)
    inner = ""
    if props.get("title"):
        inner += f"{pad}<h3>{self.text(props.get('title'), ph)}</h3>\n"
    bars = ""
    for item in data:
        height = round(float(item.get("value") or 0) / peak * 100)
        style = f" style={{{{height: '{height}%'}}}}" if self.jsx else f' style="height: {height}%"'
        title = f"{item.get('label') or ''}: {item.get('value') or 0}"
        bars += (
            f"{pad}  <div{self.attr('class', 'ss-chart-bar')}{style}"
            f"{self.attr('title', title)}></div>\n"
        )
    inner += f"{pad}<div{self.attr('class', 'ss-chart-bars')}>\n{bars}{pad}</div>\n"
    return self._element(
        node, "div", inner, indent, extra_attrs=self.attr("data-chart", props.get("kind") or "bar")
    )


def _h_slot(self: _Renderer, node: dict, indent: int, ph: str | None) -> str:
    # Slot inside a per-file custom component definition.
    pad = "  " * indent
    if self.jsx:
        return f"{pad}{{children}}\n"
    if self.dialect == "vue":
        return f"{pad}<slot></slot>\n"
    return self._children(node, indent, ph)


for _name, _handler in list(globals().items()):
    if _name.startswith("_h_"):
        setattr(_Renderer, f"_node_{_name[3:]}", _handler)


# -- shared assets ------------------------------------------------------------------

_APP_JS = """\
// Generated by Spanstack Visual Development. Build Anything. Connect Everything.
// Forms post JSON; data bindings fetch JSON and render values.
// An optional auth token is read from localStorage["spanstack_token"].
(function () {
  "use strict";
  function authHeaders() {
    var headers = { "Content-Type": "application/json" };
    var token = window.localStorage.getItem("spanstack_token");
    if (token) headers["Authorization"] = "Bearer " + token;
    return headers;
  }
  function jsonPath(data, path) {
    if (!path) return data;
    return path.split(".").reduce(function (acc, key) {
      return acc == null ? undefined : acc[key];
    }, data);
  }
  function escapeHtml(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }
  document.querySelectorAll("[data-spanstack-form]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      var payload = {};
      new FormData(form).forEach(function (value, key) { payload[key] = value; });
      fetch(form.dataset.endpoint, {
        method: form.dataset.method || "POST",
        headers: authHeaders(),
        body: JSON.stringify(payload),
      }).then(function (response) {
        return response.json().catch(function () { return {}; }).then(function (data) {
          if (data && data.token) {
            window.localStorage.setItem("spanstack_token", data.token);
          }
          form.dispatchEvent(new CustomEvent("spanstack:submitted", {
            bubbles: true, detail: { status: response.status, data: data },
          }));
        });
      });
    });
  });
  document.querySelectorAll("[data-bind-endpoint]").forEach(function (element) {
    fetch(element.dataset.bindEndpoint, { headers: authHeaders() })
      .then(function (response) { return response.json(); })
      .then(function (data) {
        var value = jsonPath(data, element.dataset.bindPath);
        if (value === undefined) return;
        var target = element.dataset.bindTarget;
        if (target === "src" || target === "href") element.setAttribute(target, value);
        else element.textContent = value;
      }).catch(function () { /* keep static fallback content */ });
  });
  document.querySelectorAll("[data-bind-repeat]").forEach(function (list) {
    var template = list.querySelector("[data-bind-template]");
    if (!template) return;
    fetch(list.dataset.bindRepeat, { headers: authHeaders() })
      .then(function (response) { return response.json(); })
      .then(function (data) {
        var items = jsonPath(data, list.dataset.bindPath);
        if (!Array.isArray(items)) return;
        list.innerHTML = "";
        items.forEach(function (item) {
          var clone = template.cloneNode(true);
          clone.removeAttribute("data-bind-template");
          clone.innerHTML = clone.innerHTML.replace(/\\{\\{\\s*([\\w.]+)\\s*\\}\\}/g,
            function (_match, field) { return escapeHtml(jsonPath(item, field)); });
          list.appendChild(clone);
        });
      }).catch(function () { /* keep static fallback content */ });
  });
  document.querySelectorAll("[data-spanstack-tabs]").forEach(function (tabs) {
    tabs.querySelectorAll("[data-tab]").forEach(function (button) {
      button.addEventListener("click", function () {
        tabs.querySelectorAll("[data-tab]").forEach(function (other) {
          other.setAttribute("aria-selected", other === button ? "true" : "false");
        });
        tabs.querySelectorAll("[data-panel]").forEach(function (panel) {
          panel.hidden = panel.dataset.panel !== button.dataset.tab;
        });
      });
    });
  });
  document.querySelectorAll("[data-open-dialog]").forEach(function (button) {
    button.addEventListener("click", function () {
      var dialog = document.getElementById(button.dataset.openDialog);
      if (dialog && dialog.showModal) dialog.showModal();
    });
  });
})();
"""


def _css_for(project: dict[str, Any], renderers: list[_Renderer], styling: str) -> str:
    parts = [theme_to_css_vars(project.get("theme") or {})]
    if styling == "css":
        parts.append(_BASE_CSS)
    node_css: dict[str, dict[str, str]] = {}
    responsive: dict[str, dict[str, dict[str, str]]] = {}
    for renderer in renderers:
        node_css.update(renderer.node_css)
        responsive.update(renderer.responsive_css)
    for class_name in sorted(node_css):
        declarations = "; ".join(f"{k}: {v}" for k, v in node_css[class_name].items())
        parts.append(f".{class_name} {{ {declarations}; }}\n")
    for breakpoint, width in (("tablet", "1024px"), ("mobile", "640px")):
        rules = []
        for class_name in sorted(responsive):
            styles = responsive[class_name].get(breakpoint) or {}
            if styles:
                declarations = "; ".join(f"{k}: {v}" for k, v in styles.items())
                rules.append(f"  .{class_name} {{ {declarations}; }}")
        if rules:
            parts.append(f"@media (max-width: {width}) {{\n" + "\n".join(rules) + "\n}\n")
    return "".join(parts)


def _page_slug(page: dict[str, Any]) -> str:
    route = str(page.get("route") or "/").strip("/")
    return slugify(route.replace("/", "-") or str(page.get("name") or "home"), "home")


def _fetch_helper_js(
    *, bindings: bool = True, form: bool = True, submit_function: bool = True
) -> str:
    """Fetch/submit helpers, only the parts the output actually calls.

    Emitting all three unconditionally leaves unused declarations on
    static pages (a hard error under ``noUnusedLocals``).
    """
    if not bindings and not form:
        return ""
    parts = [
        "async function spanstackFetch(endpoint: string, "
        "options: RequestInit = {}): Promise<any> {\n"
        '  const token = typeof localStorage !== "undefined"\n'
        '    ? localStorage.getItem("spanstack_token") : null;\n'
        "  const response = await fetch(endpoint, {\n"
        "    ...options,\n"
        '    headers: { "Content-Type": "application/json",\n'
        "      ...(token ? { Authorization: `Bearer ${token}` } : {}),\n"
        "      ...(options.headers || {}) },\n"
        "  });\n"
        "  return response.json().catch(() => ({}));\n"
        "}\n"
    ]
    if bindings:
        parts.append(
            "function jsonPath(data: any, path: string): any {\n"
            "  if (!path) return data;\n"
            '  return path.split(".").reduce((acc: any, key: string) => acc?.[key], data);\n'
            "}\n"
        )
    if form and submit_function:
        parts.append(
            "async function submitForm(\n"
            "    event: { preventDefault(): void; currentTarget: EventTarget | null },\n"
            "    endpoint: string, method: string): Promise<any> {\n"
            "  event.preventDefault();\n"
            "  const form = event.currentTarget as HTMLFormElement;\n"
            "  const payload = Object.fromEntries(new FormData(form));\n"
            "  const data = await spanstackFetch(endpoint,\n"
            "    { method, body: JSON.stringify(payload) });\n"
            '  if (data && data.token) localStorage.setItem("spanstack_token", data.token);\n'
            "  return data;\n"
            "}\n"
        )
    return "".join(parts)


def _binding_code_jsx(renderer: _Renderer) -> tuple[str, str]:
    """(state declarations, effect body) for react/next pages."""
    if not renderer.bindings:
        return "", ""
    states = ""
    effects = ""
    for binding in renderer.bindings:
        initial = "[]" if binding["repeat"] else '""'
        setter = "set" + binding["var"][:1].upper() + binding["var"][1:]
        states += f"  const [{binding['var']}, {setter}] = useState<any>({initial});\n"
        effects += (
            f"    spanstackFetch({json.dumps(binding['endpoint'])}).then((data) => "
            f"{setter}(jsonPath(data, {json.dumps(binding['jsonPath'])})));\n"
        )
    return states, effects


def _binding_code_vue(renderer: _Renderer) -> tuple[str, str]:
    if not renderer.bindings:
        return "", ""
    states = ""
    effects = ""
    for binding in renderer.bindings:
        initial = "[]" if binding["repeat"] else '""'
        states += f"const {binding['var']} = ref<any>({initial});\n"
        effects += (
            f"  {binding['var']}.value = jsonPath(await spanstackFetch("
            f"{json.dumps(binding['endpoint'])}), {json.dumps(binding['jsonPath'])});\n"
        )
    return states, effects


def _props_interface(definition: dict[str, Any]) -> str:
    lines = []
    type_map = {
        "string": "string",
        "text": "string",
        "number": "number",
        "boolean": "boolean",
        "list": "unknown[]",
        "select": "string",
    }
    for name, spec in (definition.get("propsSchema") or {}).items():
        kind = str(spec.get("type") or spec.get("kind")) if isinstance(spec, dict) else ""
        ts_type = type_map.get(kind, "unknown")
        lines.append(f"  {camel(str(name))}?: {ts_type};")
    return "\n".join(lines)


# -- target generators ---------------------------------------------------------------


def _generate_html(project: dict, styling: str, report: dict) -> dict[str, str]:
    files: dict[str, str] = {}
    renderers: list[_Renderer] = []
    for page in project["pages"]:
        renderer = _Renderer(project, "html", styling, report)
        body = renderer.render(page["root"], 1)
        renderers.append(renderer)
        head_extra = ""
        if styling == "tailwind":
            head_extra = '<script src="https://cdn.tailwindcss.com"></script>\n'
            report["warnings"].append("tailwind html uses the Tailwind Play CDN script")
        elif styling == "bootstrap":
            head_extra = (
                '<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/'
                'bootstrap@5/dist/css/bootstrap.min.css">\n'
            )
            report["warnings"].append("bootstrap html loads Bootstrap 5 CSS from CDN")
        slug = _page_slug(page)
        filename = "index.html" if page["route"] == "/" else f"{slug}.html"
        files[filename] = (
            "<!DOCTYPE html>\n"
            '<html lang="en" dir="ltr">\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            f"<title>{escape_text(page['name'])} — {escape_text(project['name'])}</title>\n"
            '<link rel="stylesheet" href="styles.css">\n'
            f"{head_extra}</head>\n<body>\n{body}"
            '<script src="app.js"></script>\n</body>\n</html>\n'
        )
    files["styles.css"] = _css_for(project, renderers, styling)
    files["app.js"] = _APP_JS
    return files


def _custom_component_files(
    project: dict, dialect: str, styling: str, report: dict
) -> tuple[dict[str, str], list[_Renderer]]:
    files: dict[str, str] = {}
    renderers: list[_Renderer] = []
    for definition in project.get("components") or []:
        name = pascal(definition.get("name") or definition["id"])
        renderer = _Renderer(project, dialect, styling, report, component_per_file=True)
        body = renderer.render(definition["root"], 2, placeholder="props")
        renderers.append(renderer)
        helper = _fetch_helper_js(bindings=bool(renderer.bindings), form=renderer.has_form)
        if dialect == "jsx":
            interface = _props_interface(definition)
            imports = 'import type { ReactNode } from "react";\n'
            if renderer.bindings:
                imports += 'import { useEffect, useState } from "react";\n'
            states, effects = _binding_code_jsx(renderer)
            effect_block = f"  useEffect(() => {{\n{effects}  }}, []);\n" if effects else ""
            uses_children = "{children}" in body
            param = "props" if uses_children or "props." in body else "_props"
            destructure = "  const { children } = props;\n" if uses_children else ""
            files[f"src/components/{name}.tsx"] = (
                f"{imports}\n"
                f"export interface {name}Props {{\n{interface}\n"
                "  children?: ReactNode;\n}\n\n"
                + (f"{helper}\n" if helper else "")
                + f"export default function {name}({param}: {name}Props) {{\n"
                f"{destructure}{states}{effect_block}"
                f"  return (\n{body}  );\n}}\n"
            )
        else:
            states, effects = _binding_code_vue(renderer)
            imports = 'import { onMounted, ref } from "vue";\n' if renderer.bindings else ""
            mounted = f"onMounted(async () => {{\n{effects}}});\n" if effects else ""
            define = "const props = defineProps" if "props." in body else "defineProps"
            files[f"src/components/{name}.vue"] = (
                '<script setup lang="ts">\n'
                f"{imports}{helper}"
                f"{define}<{{\n{_props_interface(definition)}\n}}>();\n"
                f"{states}{mounted}</script>\n\n<template>\n" + body + "</template>\n"
            )
    return files, renderers


def _generate_react(
    project: dict, styling: str, report: dict, component_per_file: bool, nextjs: bool
) -> dict[str, str]:
    files: dict[str, str] = {}
    renderers: list[_Renderer] = []
    if component_per_file and not nextjs:
        custom_files, custom_renderers = _custom_component_files(project, "jsx", styling, report)
        files.update(custom_files)
        renderers.extend(custom_renderers)
    page_names: list[tuple[str, str]] = []
    for page in project["pages"]:
        renderer = _Renderer(
            project, "jsx", styling, report, component_per_file=component_per_file and not nextjs
        )
        body = renderer.render(page["root"], 2)
        renderers.append(renderer)
        name = pascal(page["name"])
        page_names.append((name, page["route"]))
        states, effects = _binding_code_jsx(renderer)
        hooks = "useState, useEffect" if renderer.bindings else ""
        imports = ""
        if hooks:
            imports += f'import {{ {hooks} }} from "react";\n'
        if nextjs:
            imports = '"use client";\n\n' + imports
        for component_id in sorted(renderer.used_custom):
            definition = renderer.definitions[component_id]
            comp_name = pascal(definition.get("name") or component_id)
            imports += f'import {comp_name} from "../components/{comp_name}";\n'
        if styling == "bootstrap":
            imports += 'import "bootstrap/dist/css/bootstrap.min.css";\n'
            report["warnings"].append("bootstrap react needs the bootstrap npm package")
        if styling == "tailwind":
            report["warnings"].append(
                "tailwind react assumes Tailwind is configured in the host project"
            )
        effect_block = ""
        if effects:
            effect_block = f"  useEffect(() => {{\n{effects}  }}, []);\n"
        helper = _fetch_helper_js(bindings=bool(renderer.bindings), form=renderer.has_form)
        content = (
            f"{imports}\n"
            + (f"{helper}\n" if helper else "")
            + f"export default function {name}Page() {{\n{states}{effect_block}"
            f"  return (\n{body}  );\n}}\n"
        )
        if nextjs:
            route = str(page["route"]).strip("/")
            path = f"app/{route}/page.tsx" if route else "app/page.tsx"
            files[path] = content
        else:
            files[f"src/pages/{name}.tsx"] = content
    if nextjs:
        files["app/layout.tsx"] = (
            'import "./globals.css";\nimport type { ReactNode } from "react";\n\n'
            "export default function RootLayout({ children }: { children: ReactNode }) {\n"
            '  return (\n    <html lang="en" dir="ltr">\n      <body>{children}</body>\n'
            "    </html>\n  );\n}\n"
        )
        files["app/globals.css"] = _css_for(project, renderers, styling)
    else:
        imports = "".join(f'import {name}Page from "./pages/{name}";\n' for name, _ in page_names)
        cases = "\n".join(
            f"    case {json.dumps(route)}: return <{name}Page />;" for name, route in page_names
        )
        first = page_names[0][0]
        files["src/App.tsx"] = (
            f'{imports}\nimport "./styles.css";\n\n'
            "export default function App() {\n"
            "  switch (window.location.pathname) {\n"
            f"{cases}\n    default: return <{first}Page />;\n  }}\n}}\n"
        )
        files["src/styles.css"] = _css_for(project, renderers, styling)
    return files


def _generate_vue(
    project: dict, styling: str, report: dict, component_per_file: bool, nuxt: bool
) -> dict[str, str]:
    files: dict[str, str] = {}
    renderers: list[_Renderer] = []
    if component_per_file and not nuxt:
        custom_files, custom_renderers = _custom_component_files(project, "vue", styling, report)
        files.update(custom_files)
        renderers.extend(custom_renderers)
    page_names: list[tuple[str, str]] = []
    for page in project["pages"]:
        renderer = _Renderer(
            project, "vue", styling, report, component_per_file=component_per_file and not nuxt
        )
        body = renderer.render(page["root"], 1)
        renderers.append(renderer)
        name = pascal(page["name"])
        page_names.append((name, page["route"]))
        states, effects = _binding_code_vue(renderer)
        imports = ""
        if renderer.bindings:
            imports += 'import { onMounted, ref } from "vue";\n'
        for component_id in sorted(renderer.used_custom):
            definition = renderer.definitions[component_id]
            comp_name = pascal(definition.get("name") or component_id)
            imports += f'import {comp_name} from "../components/{comp_name}.vue";\n'
        mounted = f"onMounted(async () => {{\n{effects}}});\n" if effects else ""
        helper = _fetch_helper_js(bindings=bool(renderer.bindings), form=renderer.has_form)
        script = f'<script setup lang="ts">\n{imports}{helper}{states}{mounted}</script>\n\n'
        content = script + "<template>\n" + body + "</template>\n"
        if nuxt:
            slug = _page_slug(page)
            files["pages/index.vue" if page["route"] == "/" else f"pages/{slug}.vue"] = content
        else:
            files[f"src/pages/{name}.vue"] = content
    if nuxt:
        files["assets/css/main.css"] = _css_for(project, renderers, styling)
        report["warnings"].append("nuxt: register assets/css/main.css in nuxt.config css array")
    else:
        routes = ", ".join(f"{json.dumps(route)}: {name}" for name, route in page_names)
        files["src/App.vue"] = (
            '<script setup lang="ts">\n'
            + "".join(f'import {name} from "./pages/{name}.vue";\n' for name, _ in page_names)
            + f"const pages: Record<string, any> = {{ {routes} }};\n"
            + f"const Current = pages[window.location.pathname] ?? {page_names[0][0]};\n"
            + '</script>\n\n<template>\n  <component :is="Current" />\n</template>\n'
            '<style src="./styles.css"></style>\n'
        )
        files["src/styles.css"] = _css_for(project, renderers, styling)
    return files


def _generate_angular(project: dict, styling: str, report: dict) -> dict[str, str]:
    files: dict[str, str] = {}
    renderers: list[_Renderer] = []
    report["unsupported"].append(
        "angular: routing wiring not generated; add the standalone components to your routes"
    )
    for page in project["pages"]:
        renderer = _Renderer(project, "angular", styling, report)
        body = renderer.render(page["root"], 0)
        renderers.append(renderer)
        slug = _page_slug(page)
        name = pascal(page["name"])
        fields = ""
        init = ""
        for binding in renderer.bindings:
            initial = "[]" if binding["repeat"] else '""'
            fields += f"  {binding['var']}: any = {initial};\n"
            init += (
                f"    this.{binding['var']} = jsonPath(await spanstackFetch("
                f"{json.dumps(binding['endpoint'])}), "
                f"{json.dumps(binding['jsonPath'])});\n"
            )
        files[f"src/app/{slug}/{slug}.component.html"] = body
        files[f"src/app/{slug}/{slug}.component.css"] = _css_for(project, [renderer], styling)
        helper = _fetch_helper_js(
            bindings=bool(renderer.bindings),
            form=renderer.has_form,
            submit_function=False,
        )
        submit_method = (
            "  async submitForm(endpoint: string, method: string): Promise<void> {\n"
            "    await spanstackFetch(endpoint, { method });\n  }\n"
            if renderer.has_form
            else ""
        )
        ng_imports = []
        if any(binding["repeat"] for binding in renderer.bindings):
            ng_imports.append("CommonModule")
        if renderer.has_form:
            ng_imports.append("FormsModule")
        import_lines = 'import { Component, OnInit } from "@angular/core";\n'
        if "CommonModule" in ng_imports:
            import_lines += 'import { CommonModule } from "@angular/common";\n'
        if "FormsModule" in ng_imports:
            import_lines += 'import { FormsModule } from "@angular/forms";\n'
        imports_attr = f"  imports: [{', '.join(ng_imports)}],\n" if ng_imports else ""
        files[f"src/app/{slug}/{slug}.component.ts"] = (
            import_lines + "\n" + (f"{helper}\n" if helper else "") + "@Component({\n"
            f'  selector: "app-{slug}",\n'
            "  standalone: true,\n" + imports_attr + f'  templateUrl: "./{slug}.component.html",\n'
            f'  styleUrls: ["./{slug}.component.css"],\n'
            "})\n"
            f"export class {name}Component implements OnInit {{\n{fields}"
            f"  async ngOnInit(): Promise<void> {{\n{init}  }}\n"
            f"{submit_method}}}\n"
        )
    return files


def _generate_svelte(project: dict, styling: str, report: dict) -> dict[str, str]:
    files: dict[str, str] = {}
    renderers: list[_Renderer] = []
    for page in project["pages"]:
        renderer = _Renderer(project, "svelte", styling, report)
        body = renderer.render(page["root"], 0)
        renderers.append(renderer)
        states = ""
        effects = ""
        for binding in renderer.bindings:
            initial = "[]" if binding["repeat"] else '""'
            states += f"  let {binding['var']} = $state<any>({initial});\n"
            effects += (
                f"    {binding['var']} = jsonPath(await spanstackFetch("
                f"{json.dumps(binding['endpoint'])}), "
                f"{json.dumps(binding['jsonPath'])});\n"
            )
        mounted = f"  onMount(async () => {{\n{effects}  }});\n" if effects else ""
        imports = '  import { onMount } from "svelte";\n' if effects else ""
        route = str(page["route"]).strip("/")
        path = f"src/routes/{route}/+page.svelte" if route else "src/routes/+page.svelte"
        helper = _fetch_helper_js(bindings=bool(renderer.bindings), form=renderer.has_form)
        files[path] = f'<script lang="ts">\n{imports}{helper}{states}{mounted}</script>\n\n{body}'
    files["src/app.css"] = _css_for(project, renderers, styling)
    report["warnings"].append("svelte: import src/app.css from your root +layout.svelte")
    return files


def generate(
    project: dict[str, Any],
    target: str = "html",
    styling: str = "css",
    *,
    component_per_file: bool = False,
) -> dict[str, Any]:
    """Generate code for a project. Returns {files, report}.

    ``files`` maps relative paths to content (marker comment included).
    The report lists unsupported features and warnings explicitly.
    """
    if target not in TARGETS:
        raise VisualError(f"unknown target {target!r} ({'|'.join(TARGETS)})")
    if styling not in STYLINGS:
        raise VisualError(f"unknown styling {styling!r} ({'|'.join(STYLINGS)})")
    document = validate_project(project)
    report: dict[str, Any] = {
        "target": target,
        "styling": styling,
        "unsupported": [],
        "warnings": [],
    }
    effective_styling = styling
    if styling != "css" and target not in ("html", "react"):
        report["unsupported"].append(
            f"styling {styling!r} is not supported for target {target!r}; generated css instead"
        )
        effective_styling = "css"
    if component_per_file and target not in ("react", "vue"):
        report["unsupported"].append(
            f"component-per-file is not supported for target {target!r}; "
            "custom components expanded inline"
        )
    if target == "html":
        files = _generate_html(document, effective_styling, report)
    elif target in ("react", "next"):
        files = _generate_react(
            document, effective_styling, report, component_per_file, nextjs=target == "next"
        )
    elif target in ("vue", "nuxt"):
        files = _generate_vue(
            document, effective_styling, report, component_per_file, nuxt=target == "nuxt"
        )
    elif target == "angular":
        files = _generate_angular(document, effective_styling, report)
    else:
        files = _generate_svelte(document, effective_styling, report)
    files["README.md"] = (
        f"# {document['name']} — generated by Spanstack Visual Development\n\n"
        f"Target: {target} · Styling: {styling}\n\n"
        "Build Anything. Connect Everything.\n\n"
        "Generated files carry a `spanstack:generated` marker with a content hash; "
        "regeneration refuses to overwrite manual edits unless forced.\n"
    )
    report["files"] = sorted(files)
    report["warnings"] = sorted(set(report["warnings"]))
    return {
        "files": {path: add_marker(path, content) for path, content in files.items()},
        "report": report,
    }
