"""Template-helper registry and a full showcase page built from components."""

from __future__ import annotations

from typing import Any

from spanstack_ui import components as c
from spanstack_ui.css import brand_css, style_tag


def template_helpers() -> dict[str, Any]:
    """Helpers dict for spanstack-templates (or any template) contexts.

    Usage: ``engine.render("page.html", {**template_helpers(), ...})`` then
    call e.g. ``{{ button("Save") }}`` / ``{{ brand_css() }}`` depending on
    the template engine's call syntax. Component outputs are SafeStrings.
    """
    return {
        "button": c.Button,
        "input": c.Input,
        "textarea": c.Textarea,
        "select": c.Select,
        "checkbox": c.Checkbox,
        "form": c.Form,
        "table": c.Table,
        "card": c.Card,
        "modal": c.Modal,
        "modal_trigger": c.modal_trigger,
        "alert": c.Alert,
        "badge": c.Badge,
        "pagination": c.Pagination,
        "nav": c.Nav,
        "breadcrumb": c.Breadcrumb,
        "tabs": c.Tabs,
        "tabs_script": c.tabs_script,
        "brand_css": brand_css,
        "style_tag": style_tag,
        "esc": c.esc,
        "mark_safe": c.mark_safe,
    }


def showcase_page(*, title: str = "Spanstack UI", theme: str = "dark") -> str:
    """A complete HTML page demonstrating every component in the brand theme."""
    if theme not in ("light", "dark", "auto"):
        raise ValueError(f"theme must be light/dark/auto, got {theme!r}")
    theme_attr = "" if theme == "auto" else f' data-theme="{theme}"'
    body = c.join_html(
        c.Nav(
            "Spanstack",
            [("Home", "/", True), ("Docs", "/docs"), ("Studio", "/studio")],
        ),
        c.mark_safe('<main class="ss-container ss-stack">'),
        c.Breadcrumb([("Home", "/"), ("UI", "/ui"), ("Showcase", None)]),
        c.mark_safe(f"<h1>{c.esc(title)}</h1>"),
        c.mark_safe(
            "<p>Server-rendered, accessible components in the Spanstack brand: "
            "indigo, violet and cyan on navy, Space Grotesk headings with Inter body text. "
            'Toggle themes with <code>data-theme="light"</code> / '
            '<code>data-theme="dark"</code> on the root element.</p>'
        ),
        c.Alert("Your changes were saved.", variant="success", title="Done.", dismissible=True),
        c.Card(
            c.join_html(
                c.mark_safe("<p>Cards group related content. Badges label status: </p>"),
                c.Badge("New", variant="primary"),
                " ",
                c.Badge("Beta", variant="accent"),
                " ",
                c.Badge("Stable", variant="success"),
            ),
            title="Getting started",
            footer=c.join_html(
                c.Button("Primary action"),
                " ",
                c.Button("Secondary", variant="secondary"),
                " ",
                c.modal_trigger("Open modal", "showcase-modal", variant="ghost"),
            ),
        ),
        c.Card(
            c.Form(
                [
                    c.Input(
                        "email",
                        label="Email",
                        type="email",
                        required=True,
                        autocomplete="email",
                        help_text="We never share your email.",
                    ),
                    c.Input(
                        "name",
                        label="Display name",
                        value="",
                        error="Display name is required.",
                    ),
                    c.Select(
                        "plan",
                        [("free", "Free"), ("pro", "Pro"), ("team", "Team")],
                        label="Plan",
                        selected="pro",
                    ),
                    c.Textarea("notes", label="Notes", rows=3, placeholder="Anything else?"),
                    c.Checkbox("terms", label="I agree to the terms", required=True),
                    c.Button("Save", type="submit"),
                ],
                action="/showcase",
                csrf_token="demo-token",
            ),
            title="Form controls",
        ),
        c.Table(
            [("name", "Name"), ("role", "Role"), ("status", "Status")],
            [
                {"name": "Ada", "role": "Admin", "status": c.Badge("Active", variant="success")},
                {"name": "Bibi", "role": "Editor", "status": c.Badge("Invited", variant="warning")},
                {"name": "Cyrus", "role": "Viewer", "status": c.Badge("Active", variant="success")},
            ],
            caption="Team members",
            striped=True,
            row_header=True,
        ),
        c.Tabs(
            "showcase-tabs",
            [
                ("Overview", "Tabs follow the ARIA tabs pattern with arrow-key support."),
                ("Details", "Panels are labelled by their tabs and hidden until selected."),
                ("Settings", c.Checkbox("notify", label="Email notifications", checked=True)),
            ],
            aria_label="Showcase sections",
        ),
        c.Pagination(3, 12, url_template="/showcase?page={page}"),
        c.Modal(
            "showcase-modal",
            "Confirm action",
            "This dialog uses native <dialog> semantics with a labelled title.",
            footer=c.join_html(
                c.Button("Cancel", variant="secondary", attrs={"formmethod": "dialog"}),
                " ",
                c.Button("Confirm"),
            ),
        ),
        c.mark_safe("</main>"),
        c.tabs_script(),
    )
    return (
        "<!DOCTYPE html>\n"
        f'<html lang="en"{theme_attr}>\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{c.esc(title)}</title>\n{style_tag()}\n</head>\n<body>\n{body}\n</body>\n</html>\n"
    )
