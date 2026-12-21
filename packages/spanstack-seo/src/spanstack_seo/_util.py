"""Shared validation / escaping helpers (private)."""

from __future__ import annotations

import html
from urllib.parse import urlsplit

from .errors import InvalidSeoError


def require_absolute_url(value: str, what: str = "URL") -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidSeoError(f"{what} must be a non-empty string")
    value = value.strip()
    if any(c in value for c in ' \t\r\n<>"'):
        raise InvalidSeoError(f"{what} contains illegal characters: {value!r}")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise InvalidSeoError(f"{what} must be an absolute http(s) URL: {value!r}")
    return value


def require_text(value: str, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidSeoError(f"{what} must be a non-empty string")
    return value.strip()


def esc_attr(value: object) -> str:
    """Escape a value for a double-quoted HTML/XML attribute."""
    return html.escape(str(value), quote=True)


def esc_text(value: object) -> str:
    """Escape a value for HTML/XML text content."""
    return html.escape(str(value), quote=False)
