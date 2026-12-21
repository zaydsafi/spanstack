# Sanitization for generated code (Milestone 8).
#
# Everything a visual document carries (text props, attribute props,
# URLs, style values) is untrusted input to the code generator: a
# heading that says ``<script>...`` must come out as inert text, a
# link to ``javascript:...`` must never reach the output, and a style
# value must not break out of its declaration.  These helpers are the
# single choke point; every target renderer uses them.
from __future__ import annotations

import html
import re

_ALLOWED_SCHEMES = ("http", "https", "mailto", "tel")
_SCHEME_RE = re.compile(r"^([a-zA-Z][a-zA-Z0-9+.-]*):")
# Control characters / whitespace can smuggle a scheme past naive
# checks ("java\tscript:"); strip them before deciding.
_CTRL_RE = re.compile(r"[\x00-\x20\x7f]+")
_PROP_NAME_RE = re.compile(r"^-{0,2}[a-zA-Z][a-zA-Z0-9-]*$")
_CLASS_RE = re.compile(r"[^a-zA-Z0-9_-]+")

_STYLE_BLOCKED = (
    "expression(",
    "javascript:",
    "vbscript:",
    "url(javascript",
    "url(data:text/html",
    "behavior:",
    "-moz-binding",
    "</",
    "{",
    "}",
    ";",
    "\\",
)


def escape_text(value: object) -> str:
    """Escape a value for HTML/JSX text content."""
    return html.escape("" if value is None else str(value), quote=False)


def escape_attr(value: object) -> str:
    """Escape a value for a double-quoted attribute."""
    return html.escape("" if value is None else str(value), quote=True)


def sanitize_url(value: object) -> str:
    """Return ``value`` if it is a safe URL, else ``"#"``.

    Allowed: http/https/mailto/tel schemes, fragments (``#...``),
    protocol-relative (``//host/...``) and relative paths.  Everything
    else (``javascript:``, ``data:text/html``, ``vbscript:``, ...)
    becomes ``"#"``.
    """
    url = "" if value is None else str(value).strip()
    if not url:
        return "#"
    compact = _CTRL_RE.sub("", url)
    match = _SCHEME_RE.match(compact)
    if match:
        if match.group(1).lower() in _ALLOWED_SCHEMES:
            return url
        return "#"
    return url


def sanitize_style_value(value: object) -> str | None:
    """Return a safe CSS declaration value, or ``None`` to drop it."""
    text = "" if value is None else str(value).strip()
    if not text:
        return None
    lowered = _CTRL_RE.sub("", text.lower())
    for blocked in _STYLE_BLOCKED:
        if blocked in lowered or blocked in text.lower():
            return None
    if "<" in text or ">" in text:
        return None
    return text


def sanitize_styles(styles: object) -> dict[str, str]:
    """Filter a style dict to safe ``property: value`` pairs (kebab)."""
    if not isinstance(styles, dict):
        return {}
    cleaned: dict[str, str] = {}
    for raw_name, raw_value in styles.items():
        name = kebab(str(raw_name))
        if not _PROP_NAME_RE.match(name):
            continue
        value = sanitize_style_value(raw_value)
        if value is not None:
            cleaned[name] = value
    return cleaned


def kebab(name: str) -> str:
    """``backgroundColor`` -> ``background-color`` (already-kebab kept)."""
    step = re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", name)
    return step.replace("_", "-").lower()


def camel(name: str) -> str:
    """``background-color`` -> ``backgroundColor``."""
    parts = kebab(name).split("-")
    return parts[0] + "".join(part[:1].upper() + part[1:] for part in parts[1:])


def sanitize_class(value: object) -> str:
    """Reduce a value to safe CSS class-name characters."""
    return _CLASS_RE.sub("-", str(value or "")).strip("-")


def slugify(value: object, fallback: str = "page") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")
    return slug or fallback


def pascal(value: object, fallback: str = "Page") -> str:
    parts = re.split(r"[^a-zA-Z0-9]+", str(value or ""))
    name = "".join(part[:1].upper() + part[1:] for part in parts if part)
    if not name or name[0].isdigit():
        name = fallback + name
    return name
