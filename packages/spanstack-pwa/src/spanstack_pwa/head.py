"""Install metadata: ``<head>`` tags and the install-prompt helper."""

from __future__ import annotations

import html
import json
import re

from spanstack_pwa.manifest import validate_color

_ID_RE = re.compile(r"^[A-Za-z][\w-]*$")


def _attr(value: str) -> str:
    return html.escape(str(value), quote=True)


def _check_href(value: str, field_name: str) -> str:
    lowered = str(value).strip().lower()
    if not lowered or lowered.startswith(("javascript:", "vbscript:", "data:text/html")):
        raise ValueError(f"{field_name} must be a safe URL/path, got {value!r}")
    return str(value).strip()


def head_tags(
    *,
    manifest_url: str = "/manifest.webmanifest",
    theme_color: str = "#6366F1",
    theme_color_dark: str | None = "#101426",
    app_name: str | None = None,
    description: str | None = None,
    apple_touch_icon: str | None = "/icons/apple-touch-icon.png",
    favicon: str | None = "/favicon.ico",
    status_bar_style: str = "black-translucent",
    viewport: str = "width=device-width, initial-scale=1, viewport-fit=cover",
) -> str:
    """Return install-related ``<head>`` tags (one per line, attribute-escaped)."""
    if status_bar_style not in ("default", "black", "black-translucent"):
        raise ValueError(
            f"status_bar_style must be default/black/black-translucent, got {status_bar_style!r}"
        )
    color = validate_color(theme_color, "theme_color")
    lines = [
        f'<meta name="viewport" content="{_attr(viewport)}">',
        f'<link rel="manifest" href="{_attr(_check_href(manifest_url, "manifest_url"))}">',
        f'<meta name="theme-color" content="{color}">',
    ]
    if theme_color_dark:
        dark = validate_color(theme_color_dark, "theme_color_dark")
        lines.append(
            f'<meta name="theme-color" media="(prefers-color-scheme: dark)" content="{dark}">'
        )
    if description:
        lines.append(f'<meta name="description" content="{_attr(description)}">')
    lines.append('<meta name="mobile-web-app-capable" content="yes">')
    lines.append('<meta name="apple-mobile-web-app-capable" content="yes">')
    lines.append(
        f'<meta name="apple-mobile-web-app-status-bar-style" content="{status_bar_style}">'
    )
    if app_name:
        lines.append(f'<meta name="apple-mobile-web-app-title" content="{_attr(app_name)}">')
        lines.append(f'<meta name="application-name" content="{_attr(app_name)}">')
    if apple_touch_icon:
        href = _attr(_check_href(apple_touch_icon, "apple_touch_icon"))
        lines.append(f'<link rel="apple-touch-icon" href="{href}">')
    if favicon:
        href = _attr(_check_href(favicon, "favicon"))
        lines.append(f'<link rel="icon" href="{href}">')
    return "\n".join(lines)


def install_prompt_snippet(button_id: str = "install-app") -> str:
    """HTML script wiring a (initially hidden) button to ``beforeinstallprompt``.

    The button is unhidden only when the browser offers installation, and
    hidden again after the prompt is answered or the app is installed.
    """
    if not _ID_RE.match(button_id):
        raise ValueError(f"button_id must be a simple HTML id, got {button_id!r}")
    return (
        "<script>\n"
        "(() => {\n"
        "  let deferredPrompt = null;\n"
        f"  const button = document.getElementById({json.dumps(button_id)});\n"
        "  if (!button) return;\n"
        "  button.hidden = true;\n"
        '  window.addEventListener("beforeinstallprompt", (event) => {\n'
        "    event.preventDefault();\n"
        "    deferredPrompt = event;\n"
        "    button.hidden = false;\n"
        "  });\n"
        '  button.addEventListener("click", async () => {\n'
        "    if (!deferredPrompt) return;\n"
        "    deferredPrompt.prompt();\n"
        "    await deferredPrompt.userChoice;\n"
        "    deferredPrompt = null;\n"
        "    button.hidden = true;\n"
        "  });\n"
        '  window.addEventListener("appinstalled", () => { button.hidden = true; });\n'
        "})();\n"
        "</script>"
    )
