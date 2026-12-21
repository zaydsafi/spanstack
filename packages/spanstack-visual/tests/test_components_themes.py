# Component registry, blocks, custom components, themes, sanitization.
import pytest
from spanstack_visual import (
    VisualError,
    escape_attr,
    escape_text,
    expand_custom,
    generate,
    get_block,
    instantiate_custom,
    list_blocks,
    list_components,
    list_preset_themes,
    make_node,
    new_project,
    sanitize_style_value,
    sanitize_styles,
    sanitize_url,
    theme_to_css_vars,
    validate_project,
)

EXPECTED_TYPES = {
    "section",
    "container",
    "grid",
    "flex",
    "columns",
    "divider",
    "spacer",
    "heading",
    "text",
    "image",
    "video",
    "icon",
    "button",
    "link",
    "badge",
    "card",
    "list",
    "table",
    "navbar",
    "sidebar",
    "breadcrumb",
    "tabs",
    "pagination",
    "form",
    "input",
    "textarea",
    "select",
    "checkbox",
    "radio",
    "switch",
    "date",
    "file",
    "submit",
    "alert",
    "modal",
    "toast",
    "progress",
    "stat",
    "chart",
}


def test_registry_covers_all_categories_with_schemas():
    components = list_components()
    types = {entry["type"] for entry in components}
    assert types >= EXPECTED_TYPES
    categories = {entry["category"] for entry in components}
    assert {"layout", "content", "navigation", "forms", "feedback", "data"} <= categories
    for entry in components:
        assert entry["propsSchema"] is not None
        for name, spec in entry["propsSchema"].items():
            assert "type" in spec and "default" in spec, (entry["type"], name)
            assert entry["defaultProps"][name] == spec["default"]


def test_make_node_merges_defaults():
    node = make_node("button", {"text": "Go"})
    assert node["props"]["text"] == "Go"
    assert node["props"]["variant"] == "primary"
    assert node["responsive"] == {"tablet": {}, "mobile": {}}


def test_blocks_are_fresh_brand_trees():
    blocks = list_blocks()
    assert {b["id"] for b in blocks} == {
        "hero",
        "features",
        "pricing",
        "login",
        "dashboard-shell",
        "blog-list",
    }
    hero_a, hero_b = get_block("hero"), get_block("hero")
    assert hero_a["id"] != hero_b["id"]
    text = str(hero_a)
    assert "Build Anything. Connect Everything." in text
    login = get_block("login")
    assert "/api/auth/login" in str(login)
    with pytest.raises(VisualError, match="unknown block"):
        get_block("nope")


def _definition():
    return {
        "id": "banner",
        "name": "Banner",
        "propsSchema": {"title": {"type": "string", "default": "Hello"}},
        "slots": ["default"],
        "root": make_node(
            "section",
            children=[
                make_node("heading", {"text": "{{title}}", "level": 2}),
                make_node("slot"),
            ],
        ),
    }


def test_custom_component_instantiate_and_expand():
    definition = _definition()
    instance = instantiate_custom(
        definition, {"title": "Welcome"}, [make_node("text", {"text": "Body"})]
    )
    assert instance["type"] == "custom:banner"
    expanded = expand_custom(instance, {"banner": definition})
    assert expanded["children"][0]["props"]["text"] == "Welcome"
    assert "Body" in str(expanded["children"][1])
    default = expand_custom(instantiate_custom(definition), {"banner": definition})
    assert default["children"][0]["props"]["text"] == "Hello"
    with pytest.raises(VisualError, match="unknown custom component"):
        expand_custom(instance, {})


def test_custom_component_in_project_generates():
    project = new_project("Custom")
    project["components"] = [_definition()]
    project["pages"][0]["root"]["children"] = [
        instantiate_custom(_definition(), {"title": "Hi there"})
    ]
    project = validate_project(project)
    html = generate(project, "html")["files"]["index.html"]
    assert "Hi there" in html
    per_file = generate(project, "react", component_per_file=True)["files"]
    assert "src/components/Banner.tsx" in per_file
    assert "interface BannerProps" in per_file["src/components/Banner.tsx"]
    assert "{props.title}" in per_file["src/components/Banner.tsx"]
    assert "<Banner" in per_file["src/pages/Home.tsx"]


def test_preset_themes_and_css_vars():
    themes = list_preset_themes()
    assert len(themes) >= 4
    names = {theme["name"] for theme in themes}
    assert {"spanstack-dark", "spanstack-light"} <= names
    dark = next(t for t in themes if t["name"] == "spanstack-dark")
    css = theme_to_css_vars(dark)
    assert "--color-primary: #6366F1;" in css
    assert "--color-background: #101426;" in css
    assert "--font-heading: 'Space Grotesk'" in css
    assert "--font-body: 'Inter'" in css
    assert "--font-mono: 'JetBrains Mono'" in css
    assert '[data-theme="dark"]' in css


def test_sanitize_url_allowlist():
    assert sanitize_url("https://example.com") == "https://example.com"
    assert sanitize_url("mailto:a@b.example") == "mailto:a@b.example"
    assert sanitize_url("tel:+123") == "tel:+123"
    assert sanitize_url("#section") == "#section"
    assert sanitize_url("//cdn.example.com/x.js") == "//cdn.example.com/x.js"
    assert sanitize_url("/api/posts") == "/api/posts"
    assert sanitize_url("relative/path") == "relative/path"
    for bad in (
        "javascript:alert(1)",
        "JaVaScRiPt:alert(1)",
        "java\tscript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "vbscript:x",
        "",
    ):
        assert sanitize_url(bad) == "#", bad


def test_sanitize_styles_blocks_injection():
    assert sanitize_style_value("1rem") == "1rem"
    assert sanitize_style_value("var(--color-primary)") == "var(--color-primary)"
    for bad in (
        "expression(alert(1))",
        "url(javascript:alert(1))",
        "red; } body { display: none",
        "</style><script>alert(1)</script>",
    ):
        assert sanitize_style_value(bad) is None, bad
    cleaned = sanitize_styles({"backgroundColor": "red", "x": "expression(y)", "bad name!": "1px"})
    assert cleaned == {"background-color": "red"}


def test_escape_helpers():
    assert escape_text("<script>alert(1)</script>") == "&lt;script&gt;alert(1)&lt;/script&gt;"
    assert escape_attr('a" onmouseover="alert(1)') == "a&quot; onmouseover=&quot;alert(1)"
