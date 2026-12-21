# Theme presets and design-token resolution (Milestone 8).
#
# A theme is ``{name, tokens: {colors, typography, spacing, radius,
# shadows}, dark: {colors}}``.  Tokens resolve to CSS custom
# properties: ``colors.primary`` -> ``--color-primary``,
# ``typography.heading`` -> ``--font-heading``, ``spacing.md`` ->
# ``--space-md``, ``radius.md`` -> ``--radius-md``,
# ``shadows.md`` -> ``--shadow-md``.  The dark variant overrides
# colors under ``[data-theme="dark"]``.
from __future__ import annotations

import copy
from typing import Any

from spanstack_visual.sanitize import kebab, sanitize_style_value

_TOKEN_PREFIX = {
    "colors": "color",
    "typography": "font",
    "spacing": "space",
    "radius": "radius",
    "shadows": "shadow",
}

_BRAND_TYPOGRAPHY = {
    "heading": "'Space Grotesk', system-ui, sans-serif",
    "body": "'Inter', system-ui, sans-serif",
    "mono": "'JetBrains Mono', ui-monospace, monospace",
}
_SPACING = {"xs": "0.25rem", "sm": "0.5rem", "md": "1rem", "lg": "1.5rem", "xl": "2.5rem"}
_RADIUS = {"sm": "0.375rem", "md": "0.75rem", "lg": "1rem", "full": "999px"}
_SHADOWS = {
    "sm": "0 1px 2px rgba(16, 20, 38, 0.12)",
    "md": "0 8px 24px rgba(16, 20, 38, 0.18)",
    "lg": "0 20px 48px rgba(16, 20, 38, 0.28)",
}


def _theme(name: str, colors: dict[str, str], dark: dict[str, str]) -> dict[str, Any]:
    return {
        "name": name,
        "tokens": {
            "colors": colors,
            "typography": dict(_BRAND_TYPOGRAPHY),
            "spacing": dict(_SPACING),
            "radius": dict(_RADIUS),
            "shadows": dict(_SHADOWS),
        },
        "dark": {"colors": dark},
    }


PRESET_THEMES: dict[str, dict[str, Any]] = {
    "spanstack-dark": _theme(
        "spanstack-dark",
        {
            "primary": "#6366F1",
            "secondary": "#8B5CF6",
            "accent": "#06B6D4",
            "background": "#101426",
            "surface": "#171C33",
            "text": "#F8FAFC",
            "muted": "#64748B",
            "border": "#262D4D",
            "success": "#22C55E",
            "warning": "#F59E0B",
            "danger": "#EF4444",
        },
        {
            "background": "#0B0F1F",
            "surface": "#12172B",
            "text": "#F8FAFC",
            "muted": "#94A3B8",
            "border": "#1E2542",
        },
    ),
    "spanstack-light": _theme(
        "spanstack-light",
        {
            "primary": "#6366F1",
            "secondary": "#8B5CF6",
            "accent": "#06B6D4",
            "background": "#F8FAFC",
            "surface": "#FFFFFF",
            "text": "#101426",
            "muted": "#64748B",
            "border": "#E2E8F0",
            "success": "#16A34A",
            "warning": "#D97706",
            "danger": "#DC2626",
        },
        {
            "background": "#101426",
            "surface": "#171C33",
            "text": "#F8FAFC",
            "muted": "#94A3B8",
            "border": "#262D4D",
        },
    ),
    "ocean": _theme(
        "ocean",
        {
            "primary": "#0284C7",
            "secondary": "#06B6D4",
            "accent": "#2DD4BF",
            "background": "#F0F9FF",
            "surface": "#FFFFFF",
            "text": "#0C2D48",
            "muted": "#5B7A90",
            "border": "#BAE6FD",
            "success": "#059669",
            "warning": "#D97706",
            "danger": "#DC2626",
        },
        {
            "background": "#082F49",
            "surface": "#0C3A5C",
            "text": "#F0F9FF",
            "muted": "#7DD3FC",
            "border": "#155E86",
        },
    ),
    "sunset": _theme(
        "sunset",
        {
            "primary": "#EA580C",
            "secondary": "#DB2777",
            "accent": "#F59E0B",
            "background": "#FFF7ED",
            "surface": "#FFFFFF",
            "text": "#431407",
            "muted": "#9A6B4F",
            "border": "#FED7AA",
            "success": "#16A34A",
            "warning": "#D97706",
            "danger": "#DC2626",
        },
        {
            "background": "#2A1206",
            "surface": "#3D1C0B",
            "text": "#FFF7ED",
            "muted": "#FDBA74",
            "border": "#5C2E14",
        },
    ),
}

DEFAULT_THEME_NAME = "spanstack-dark"


def get_preset_theme(name: str) -> dict[str, Any] | None:
    theme = PRESET_THEMES.get(name)
    return copy.deepcopy(theme) if theme is not None else None


def list_preset_themes() -> list[dict[str, Any]]:
    return [copy.deepcopy(theme) for theme in PRESET_THEMES.values()]


def empty_theme(name: str = DEFAULT_THEME_NAME) -> dict[str, Any]:
    preset = get_preset_theme(name) or get_preset_theme(DEFAULT_THEME_NAME)
    assert preset is not None
    return preset


def _var_lines(group: str, values: Any, indent: str = "  ") -> list[str]:
    if not isinstance(values, dict):
        return []
    prefix = _TOKEN_PREFIX.get(group, kebab(group))
    lines = []
    for key in sorted(values):
        value = sanitize_style_value(values[key])
        if value is not None:
            lines.append(f"{indent}--{prefix}-{kebab(str(key))}: {value};")
    return lines


def theme_to_css_vars(theme: dict[str, Any]) -> str:
    """Render a theme's tokens as ``:root`` + dark-variant CSS vars."""
    tokens = theme.get("tokens") if isinstance(theme, dict) else None
    tokens = tokens if isinstance(tokens, dict) else {}
    lines = [":root {"]
    for group in ("colors", "typography", "spacing", "radius", "shadows"):
        lines.extend(_var_lines(group, tokens.get(group)))
    lines.append("}")
    dark = theme.get("dark") if isinstance(theme, dict) else None
    dark_colors = dark.get("colors") if isinstance(dark, dict) else None
    dark_lines = _var_lines("colors", dark_colors)
    if dark_lines:
        lines.append('[data-theme="dark"] {')
        lines.extend(dark_lines)
        lines.append("}")
    return "\n".join(lines) + "\n"
