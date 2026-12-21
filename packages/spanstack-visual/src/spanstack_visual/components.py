# Component library registry, block templates and custom components
# (Milestone 8).
#
# Every built-in component type declares a category, a prop schema
# (``{prop: {type, default, label?, options?}}``), default props and
# styles, and whether it accepts children.  The Studio builder renders
# its palette/inspector from this registry; code generation renders
# nodes of these types to each target.
#
# Custom components are defined per project (or shared) as
# ``{id, name, propsSchema, slots, root}``.  An *instance* in a page is
# a node of type ``"custom:<id>"`` whose ``props`` override the
# definition's prop defaults and whose ``children`` fill the
# definition's ``slot`` node (type ``"slot"``).  Inside the definition
# tree, ``{{propName}}`` placeholders in text props are substituted
# with instance prop values at code-generation time
# (:func:`expand_custom`).  This ``custom:<id>`` spelling is the
# documented instance contract for the builder UI.
from __future__ import annotations

import copy
import re
import uuid
from typing import Any

from spanstack_visual.errors import VisualError


def new_id(prefix: str = "n") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def _prop(type_: str, default: Any, **extra: Any) -> dict[str, Any]:
    return {"type": type_, "default": default, **extra}


def _comp(
    type_: str,
    category: str,
    label: str,
    props: dict[str, dict[str, Any]],
    *,
    children: bool = False,
    styles: dict[str, str] | None = None,
) -> dict[str, Any]:
    return {
        "type": type_,
        "category": category,
        "label": label,
        "propsSchema": props,
        "defaultProps": {name: copy.deepcopy(spec["default"]) for name, spec in props.items()},
        "defaultStyles": styles or {},
        "childrenAllowed": children,
    }


_TEXT = {"text": _prop("string", "Text")}

COMPONENTS: dict[str, dict[str, Any]] = {
    entry["type"]: entry
    for entry in [
        # -- layout ------------------------------------------------------
        _comp("section", "layout", "Section", {}, children=True, styles={"padding": "3rem 1.5rem"}),
        _comp(
            "container",
            "layout",
            "Container",
            {"maxWidth": _prop("string", "72rem")},
            children=True,
            styles={"margin": "0 auto", "padding": "0 1rem"},
        ),
        _comp(
            "grid",
            "layout",
            "Grid",
            {"columns": _prop("number", 3), "gap": _prop("string", "1rem")},
            children=True,
            styles={"display": "grid"},
        ),
        _comp(
            "flex",
            "layout",
            "Flex",
            {
                "direction": _prop("select", "row", options=["row", "column"]),
                "gap": _prop("string", "1rem"),
                "align": _prop(
                    "select", "stretch", options=["stretch", "center", "flex-start", "flex-end"]
                ),
                "justify": _prop(
                    "select",
                    "flex-start",
                    options=["flex-start", "center", "space-between", "flex-end"],
                ),
            },
            children=True,
            styles={"display": "flex"},
        ),
        _comp(
            "columns",
            "layout",
            "Columns",
            {"count": _prop("number", 2), "gap": _prop("string", "1rem")},
            children=True,
            styles={"display": "grid"},
        ),
        _comp("divider", "layout", "Divider", {}),
        _comp("spacer", "layout", "Spacer", {"height": _prop("string", "2rem")}),
        # -- content -----------------------------------------------------
        _comp(
            "heading",
            "content",
            "Heading",
            {
                "text": _prop("string", "Heading"),
                "level": _prop("select", 2, options=[1, 2, 3, 4, 5, 6]),
            },
        ),
        _comp("text", "content", "Text", {"text": _prop("text", "Paragraph text.")}),
        _comp(
            "image", "content", "Image", {"src": _prop("string", ""), "alt": _prop("string", "")}
        ),
        _comp(
            "video",
            "content",
            "Video",
            {
                "src": _prop("string", ""),
                "poster": _prop("string", ""),
                "controls": _prop("boolean", True),
            },
        ),
        _comp("icon", "content", "Icon", {"name": _prop("string", "star")}),
        _comp(
            "button",
            "content",
            "Button",
            {
                "text": _prop("string", "Button"),
                "href": _prop("string", "#"),
                "variant": _prop("select", "primary", options=["primary", "secondary", "ghost"]),
            },
        ),
        _comp(
            "link",
            "content",
            "Link",
            {"text": _prop("string", "Link"), "href": _prop("string", "#")},
        ),
        _comp("badge", "content", "Badge", {"text": _prop("string", "Badge")}),
        _comp(
            "card",
            "content",
            "Card",
            {"title": _prop("string", "Card title"), "text": _prop("text", "Card body.")},
            children=True,
        ),
        _comp(
            "list",
            "content",
            "List",
            {
                "items": _prop("list", ["First item", "Second item"]),
                "ordered": _prop("boolean", False),
            },
            children=True,
        ),
        _comp(
            "table",
            "content",
            "Table",
            {
                "headers": _prop("list", ["Name", "Value"]),
                "rows": _prop("list", [["Alpha", "1"], ["Beta", "2"]]),
            },
        ),
        # -- navigation --------------------------------------------------
        _comp(
            "navbar",
            "navigation",
            "Navbar",
            {
                "brand": _prop("string", "Spanstack"),
                "links": _prop(
                    "list",
                    [{"label": "Home", "href": "#"}, {"label": "Features", "href": "#features"}],
                ),
            },
            children=True,
        ),
        _comp(
            "sidebar",
            "navigation",
            "Sidebar",
            {
                "links": _prop(
                    "list",
                    [
                        {"label": "Dashboard", "href": "#"},
                        {"label": "Settings", "href": "#settings"},
                    ],
                )
            },
            children=True,
        ),
        _comp(
            "breadcrumb",
            "navigation",
            "Breadcrumb",
            {
                "items": _prop(
                    "list", [{"label": "Home", "href": "/"}, {"label": "Page", "href": "#"}]
                )
            },
        ),
        _comp(
            "tabs",
            "navigation",
            "Tabs",
            {
                "tabs": _prop(
                    "list",
                    [
                        {"label": "Tab one", "text": "First panel."},
                        {"label": "Tab two", "text": "Second panel."},
                    ],
                )
            },
            children=True,
        ),
        _comp(
            "pagination",
            "navigation",
            "Pagination",
            {"pages": _prop("number", 3), "current": _prop("number", 1)},
        ),
        # -- forms ---------------------------------------------------------
        _comp(
            "form",
            "forms",
            "Form",
            {
                "endpoint": _prop("string", "/api/submit"),
                "method": _prop("select", "POST", options=["POST", "PUT", "PATCH"]),
                "submitText": _prop("string", "Submit"),
            },
            children=True,
        ),
        _comp(
            "input",
            "forms",
            "Input",
            {
                "label": _prop("string", "Label"),
                "name": _prop("string", "field"),
                "inputType": _prop(
                    "select", "text", options=["text", "email", "password", "number", "tel", "url"]
                ),
                "placeholder": _prop("string", ""),
                "required": _prop("boolean", False),
            },
        ),
        _comp(
            "textarea",
            "forms",
            "Textarea",
            {
                "label": _prop("string", "Label"),
                "name": _prop("string", "message"),
                "placeholder": _prop("string", ""),
                "rows": _prop("number", 4),
                "required": _prop("boolean", False),
            },
        ),
        _comp(
            "select",
            "forms",
            "Select",
            {
                "label": _prop("string", "Label"),
                "name": _prop("string", "choice"),
                "options": _prop("list", ["Option one", "Option two"]),
            },
        ),
        _comp(
            "checkbox",
            "forms",
            "Checkbox",
            {
                "label": _prop("string", "Accept"),
                "name": _prop("string", "accept"),
                "checked": _prop("boolean", False),
            },
        ),
        _comp(
            "radio",
            "forms",
            "Radio group",
            {
                "label": _prop("string", "Choose"),
                "name": _prop("string", "choice"),
                "options": _prop("list", ["One", "Two"]),
            },
        ),
        _comp(
            "switch",
            "forms",
            "Switch",
            {
                "label": _prop("string", "Enabled"),
                "name": _prop("string", "enabled"),
                "checked": _prop("boolean", False),
            },
        ),
        _comp(
            "date",
            "forms",
            "Date",
            {
                "label": _prop("string", "Date"),
                "name": _prop("string", "date"),
                "required": _prop("boolean", False),
            },
        ),
        _comp(
            "file",
            "forms",
            "File upload",
            {
                "label": _prop("string", "File"),
                "name": _prop("string", "file"),
                "accept": _prop("string", ""),
            },
        ),
        _comp("submit", "forms", "Submit button", {"text": _prop("string", "Submit")}),
        # -- feedback ------------------------------------------------------
        _comp(
            "alert",
            "feedback",
            "Alert",
            {
                "text": _prop("text", "Heads up."),
                "variant": _prop(
                    "select", "info", options=["info", "success", "warning", "danger"]
                ),
            },
        ),
        _comp(
            "modal",
            "feedback",
            "Modal",
            {
                "title": _prop("string", "Dialog"),
                "text": _prop("text", "Dialog body."),
                "openText": _prop("string", "Open dialog"),
            },
            children=True,
        ),
        _comp("toast", "feedback", "Toast", {"text": _prop("string", "Saved.")}),
        _comp(
            "progress",
            "feedback",
            "Progress",
            {"value": _prop("number", 50), "label": _prop("string", "Progress")},
        ),
        # -- data ------------------------------------------------------------
        _comp(
            "stat",
            "data",
            "Stat",
            {
                "label": _prop("string", "Metric"),
                "value": _prop("string", "0"),
                "hint": _prop("string", ""),
            },
        ),
        _comp(
            "chart",
            "data",
            "Chart",
            {
                "title": _prop("string", "Chart"),
                "kind": _prop("select", "bar", options=["bar", "line", "pie"]),
                "data": _prop("list", [{"label": "A", "value": 3}, {"label": "B", "value": 7}]),
            },
        ),
        # -- structural --------------------------------------------------------
        _comp("slot", "layout", "Slot", {"name": _prop("string", "default")}, children=True),
    ]
}

CATEGORIES = ("layout", "content", "navigation", "forms", "feedback", "data")


def list_components() -> list[dict[str, Any]]:
    return [copy.deepcopy(COMPONENTS[key]) for key in sorted(COMPONENTS)]


def get_component(type_: str) -> dict[str, Any] | None:
    entry = COMPONENTS.get(type_)
    return copy.deepcopy(entry) if entry is not None else None


def is_custom_type(type_: str) -> bool:
    return isinstance(type_, str) and type_.startswith("custom:") and len(type_) > 7


def make_node(
    type_: str,
    props: dict[str, Any] | None = None,
    children: list[dict[str, Any]] | None = None,
    *,
    styles: dict[str, str] | None = None,
    name: str | None = None,
    node_id: str | None = None,
) -> dict[str, Any]:
    """Create a node with registry defaults merged under ``props``."""
    entry = COMPONENTS.get(type_)
    merged_props: dict[str, Any] = {}
    merged_styles: dict[str, str] = {}
    if entry is not None:
        merged_props = copy.deepcopy(entry["defaultProps"])
        merged_styles = dict(entry["defaultStyles"])
    if props:
        merged_props.update(copy.deepcopy(props))
    if styles:
        merged_styles.update(styles)
    node: dict[str, Any] = {
        "id": node_id or new_id(),
        "type": type_,
        "props": merged_props,
        "styles": merged_styles,
        "responsive": {"tablet": {}, "mobile": {}},
        "children": children or [],
        "bindings": {},
        "events": {},
    }
    if name:
        node["name"] = name
    return node


# -- block templates -----------------------------------------------------------
# Brand-styled node trees the builder inserts as a unit.  Each call
# returns fresh ids so a block can be inserted repeatedly.


def _hero() -> dict[str, Any]:
    return make_node(
        "section",
        children=[
            make_node(
                "container",
                children=[
                    make_node("badge", {"text": "Spanstack Framework"}),
                    make_node(
                        "heading",
                        {"text": "Build Anything. Connect Everything.", "level": 1},
                        styles={"font-size": "3rem", "font-family": "var(--font-heading)"},
                    ),
                    make_node(
                        "text",
                        {
                            "text": "Design pages visually and generate real code "
                            "for HTML, React, Vue and more."
                        },
                        styles={"color": "var(--color-muted)", "font-size": "1.125rem"},
                    ),
                    make_node(
                        "flex",
                        {"gap": "0.75rem"},
                        children=[
                            make_node("button", {"text": "Get started", "href": "#features"}),
                            make_node(
                                "button",
                                {"text": "View pricing", "href": "#pricing", "variant": "ghost"},
                            ),
                        ],
                    ),
                ],
            ),
        ],
        styles={
            "background": "var(--color-background)",
            "color": "var(--color-text)",
            "text-align": "center",
            "padding": "5rem 1.5rem",
        },
    )


def _features() -> dict[str, Any]:
    cards = [
        ("Visual editing", "Compose pages from a component library with themes and tokens."),
        ("Real code", "Generate runnable HTML or framework code you own."),
        ("Data binding", "Bind props and lists to your API endpoints."),
    ]
    return make_node(
        "section",
        children=[
            make_node(
                "container",
                children=[
                    make_node("heading", {"text": "Features", "level": 2}),
                    make_node(
                        "grid",
                        {"columns": 3},
                        children=[
                            make_node("card", {"title": title, "text": text})
                            for title, text in cards
                        ],
                    ),
                ],
            ),
        ],
    )


def _pricing() -> dict[str, Any]:
    plans = [
        ("Starter", "$0", ["1 project", "HTML export"]),
        ("Pro", "$12", ["Unlimited projects", "All code targets", "Custom components"]),
        ("Team", "$39", ["Shared library", "Version history", "Priority support"]),
    ]
    return make_node(
        "section",
        children=[
            make_node(
                "container",
                children=[
                    make_node("heading", {"text": "Pricing", "level": 2}),
                    make_node(
                        "grid",
                        {"columns": 3},
                        children=[
                            make_node(
                                "card",
                                {"title": f"{name} — {price}", "text": ""},
                                children=[
                                    make_node("list", {"items": features}),
                                    make_node("button", {"text": f"Choose {name}", "href": "#"}),
                                ],
                            )
                            for name, price, features in plans
                        ],
                    ),
                ],
            ),
        ],
    )


def _login() -> dict[str, Any]:
    form = make_node(
        "form",
        {"endpoint": "/api/auth/login", "method": "POST", "submitText": "Sign in"},
        children=[
            make_node("heading", {"text": "Sign in", "level": 2}),
            make_node(
                "input", {"label": "Email", "name": "email", "inputType": "email", "required": True}
            ),
            make_node(
                "input",
                {
                    "label": "Password",
                    "name": "password",
                    "inputType": "password",
                    "required": True,
                },
            ),
            make_node("submit", {"text": "Sign in"}),
        ],
    )
    form["events"] = {"submit": {"endpoint": "/api/auth/login", "method": "POST"}}
    return make_node(
        "section",
        children=[
            make_node("container", {"maxWidth": "26rem"}, children=[form]),
        ],
    )


def _dashboard_shell() -> dict[str, Any]:
    return make_node(
        "flex",
        {"gap": "0"},
        children=[
            make_node(
                "sidebar",
                {
                    "links": [
                        {"label": "Dashboard", "href": "#"},
                        {"label": "Projects", "href": "#projects"},
                        {"label": "Settings", "href": "#settings"},
                    ]
                },
            ),
            make_node(
                "section",
                children=[
                    make_node("heading", {"text": "Dashboard", "level": 1}),
                    make_node(
                        "grid",
                        {"columns": 3},
                        children=[
                            make_node("stat", {"label": "Projects", "value": "12"}),
                            make_node("stat", {"label": "Pages", "value": "48"}),
                            make_node("stat", {"label": "Exports", "value": "7"}),
                        ],
                    ),
                    make_node("chart", {"title": "Activity"}),
                ],
                styles={"flex": "1"},
            ),
        ],
    )


def _blog_list() -> dict[str, Any]:
    posts = make_node(
        "list",
        {"items": []},
        children=[
            make_node("card", {"title": "{{title}}", "text": "{{excerpt}}"}),
        ],
    )
    posts["bindings"] = {"repeat": {"endpoint": "/api/posts", "jsonPath": "posts"}}
    return make_node(
        "section",
        children=[
            make_node(
                "container",
                children=[
                    make_node("heading", {"text": "Latest posts", "level": 2}),
                    posts,
                ],
            ),
        ],
    )


_BLOCK_FACTORIES = {
    "hero": ("Hero", "Brand hero with headline and calls to action.", _hero),
    "features": ("Features", "Three feature cards.", _features),
    "pricing": ("Pricing", "Three pricing plans.", _pricing),
    "login": ("Login", "Sign-in form posting to /api/auth/login.", _login),
    "dashboard-shell": ("Dashboard shell", "Sidebar + stats + chart.", _dashboard_shell),
    "blog-list": ("Blog list", "Data-bound list repeating over /api/posts.", _blog_list),
}


def list_blocks() -> list[dict[str, Any]]:
    """Block metadata with a fresh sample tree for each block."""
    return [
        {"id": block_id, "name": name, "description": description, "root": factory()}
        for block_id, (name, description, factory) in _BLOCK_FACTORIES.items()
    ]


def get_block(block_id: str) -> dict[str, Any]:
    entry = _BLOCK_FACTORIES.get(block_id)
    if entry is None:
        raise VisualError(f"unknown block template: {block_id!r}", status=404)
    return entry[2]()


# -- custom components -----------------------------------------------------------

_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")


def instantiate_custom(
    definition: dict[str, Any],
    props: dict[str, Any] | None = None,
    children: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Create an instance node (``custom:<id>``) with prop overrides."""
    component_id = str(definition.get("id") or "")
    if not component_id:
        raise VisualError("custom component definition needs an id")
    defaults = {
        name: copy.deepcopy(spec.get("default"))
        for name, spec in (definition.get("propsSchema") or {}).items()
        if isinstance(spec, dict)
    }
    defaults.update(copy.deepcopy(props or {}))
    return make_node(
        f"custom:{component_id}",
        defaults,
        children or [],
        name=str(definition.get("name") or component_id),
    )


def expand_custom(
    node: dict[str, Any], definitions: dict[str, dict[str, Any]], _depth: int = 0
) -> dict[str, Any]:
    """Expand a ``custom:<id>`` instance into its definition tree.

    Prop placeholders (``{{name}}``) in text-like props are replaced
    with instance values; the definition's ``slot`` node is replaced
    by the instance's children.  Unknown ids raise VisualError.
    """
    if _depth > 16:
        raise VisualError("custom component expansion too deep (cycle?)")
    component_id = str(node.get("type", ""))[len("custom:") :]
    definition = definitions.get(component_id)
    if definition is None:
        raise VisualError(f"unknown custom component: {component_id!r}", status=404)
    values = {
        name: spec.get("default")
        for name, spec in (definition.get("propsSchema") or {}).items()
        if isinstance(spec, dict)
    }
    values.update(node.get("props") or {})
    slot_children = copy.deepcopy(node.get("children") or [])

    def substitute(value: Any) -> Any:
        if isinstance(value, str):
            return _PLACEHOLDER_RE.sub(lambda m: str(values.get(m.group(1), "")), value)
        if isinstance(value, list):
            return [substitute(item) for item in value]
        if isinstance(value, dict):
            return {key: substitute(item) for key, item in value.items()}
        return value

    def walk(current: dict[str, Any]) -> dict[str, Any]:
        if current.get("type") == "slot":
            return make_node(
                "flex",
                {"direction": "column"},
                copy.deepcopy(slot_children),
                node_id=str(current.get("id") or new_id()),
            )
        expanded = copy.deepcopy(current)
        expanded["props"] = substitute(expanded.get("props") or {})
        expanded["children"] = [
            expand_custom(child, definitions, _depth + 1)
            if is_custom_type(str(child.get("type", "")))
            else walk(child)
            for child in expanded.get("children") or []
        ]
        return expanded

    root = definition.get("root") or {}
    result = walk(copy.deepcopy(root))
    # Instance-level styles/bindings/events win over the definition root.
    if node.get("styles"):
        result["styles"] = {**(result.get("styles") or {}), **node["styles"]}
    if node.get("bindings"):
        result["bindings"] = node["bindings"]
    if node.get("events"):
        result["events"] = node["events"]
    if node.get("hidden"):
        result["hidden"] = True
    return result
