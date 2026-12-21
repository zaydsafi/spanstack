"""Web app manifest generation and validation (W3C Web App Manifest)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

DISPLAY_MODES = ("fullscreen", "standalone", "minimal-ui", "browser")
ORIENTATIONS = (
    "any",
    "natural",
    "landscape",
    "landscape-primary",
    "landscape-secondary",
    "portrait",
    "portrait-primary",
    "portrait-secondary",
)
ICON_PURPOSES = ("any", "maskable", "monochrome")
_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_SIZES_RE = re.compile(r"^(?:any|\d+x\d+(?: \d+x\d+)*)$")
_MIME_RE = re.compile(r"^[\w.+-]+/[\w.+-]+$")


def validate_color(value: str, field_name: str = "color") -> str:
    """Return the normalized (lowercase) hex color or raise ValueError."""
    if not isinstance(value, str) or not _COLOR_RE.match(value.strip()):
        raise ValueError(f"{field_name} must be a hex color like #6366F1, got {value!r}")
    return value.strip().lower()


def _validate_url(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty URL/path")
    value = value.strip()
    lowered = value.lower()
    if lowered.startswith(("javascript:", "data:text/html", "vbscript:")):
        raise ValueError(f"{field_name} uses a disallowed scheme: {value!r}")
    if any(ch.isspace() for ch in value):
        raise ValueError(f"{field_name} must not contain whitespace: {value!r}")
    return value


@dataclass(frozen=True)
class Icon:
    """One manifest icon entry."""

    src: str
    sizes: str = "192x192"
    type: str = "image/png"
    purpose: str = "any"

    def __post_init__(self) -> None:
        object.__setattr__(self, "src", _validate_url(self.src, "icon src"))
        sizes = self.sizes.strip().lower() if isinstance(self.sizes, str) else ""
        if not _SIZES_RE.match(sizes):
            raise ValueError(f"icon sizes must look like '192x192' or 'any', got {self.sizes!r}")
        object.__setattr__(self, "sizes", sizes)
        if not _MIME_RE.match(self.type or ""):
            raise ValueError(f"icon type must be a MIME type, got {self.type!r}")
        purposes = self.purpose.split() if isinstance(self.purpose, str) else []
        if not purposes or any(p not in ICON_PURPOSES for p in purposes):
            raise ValueError(
                f"icon purpose must be space-separated {ICON_PURPOSES}, got {self.purpose!r}"
            )
        object.__setattr__(self, "purpose", " ".join(purposes))

    @property
    def max_dimension(self) -> int:
        """Largest declared width in px (0 for scalable 'any')."""
        if self.sizes == "any":
            return 0
        return max(int(part.split("x")[0]) for part in self.sizes.split())

    def to_dict(self) -> dict[str, str]:
        return {"src": self.src, "sizes": self.sizes, "type": self.type, "purpose": self.purpose}


@dataclass
class Manifest:
    """A validated web app manifest. Hard errors raise ValueError on creation;

    softer installability problems are reported by :meth:`warnings`.
    """

    name: str
    short_name: str | None = None
    description: str = ""
    start_url: str = "/"
    scope: str | None = None
    display: str = "standalone"
    orientation: str = "any"
    theme_color: str = "#6366f1"
    background_color: str = "#101426"
    lang: str = "en"
    dir: str = "ltr"
    id: str | None = None
    categories: list[str] = field(default_factory=list)
    icons: list[Icon] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("manifest name is required")
        self.name = self.name.strip()
        self.short_name = (self.short_name or self.name).strip()
        if not self.short_name:
            raise ValueError("manifest short_name must not be empty")
        self.start_url = _validate_url(self.start_url, "start_url")
        if self.scope is not None:
            self.scope = _validate_url(self.scope, "scope")
            if self.start_url.startswith("/") and not self.start_url.startswith(self.scope):
                raise ValueError("start_url must be within scope")
        if self.display not in DISPLAY_MODES:
            raise ValueError(f"display must be one of {DISPLAY_MODES}, got {self.display!r}")
        if self.orientation not in ORIENTATIONS:
            raise ValueError(f"orientation must be one of {ORIENTATIONS}, got {self.orientation!r}")
        self.theme_color = validate_color(self.theme_color, "theme_color")
        self.background_color = validate_color(self.background_color, "background_color")
        if self.dir not in ("ltr", "rtl", "auto"):
            raise ValueError(f"dir must be ltr/rtl/auto, got {self.dir!r}")
        if not re.match(r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$", self.lang or ""):
            raise ValueError(f"lang must be a BCP-47 tag like 'en' or 'ps-AF', got {self.lang!r}")
        self.icons = [icon if isinstance(icon, Icon) else Icon(**icon) for icon in self.icons]
        self.categories = [str(c).strip() for c in self.categories if str(c).strip()]

    def warnings(self) -> list[str]:
        """Installability hints (Chrome criteria); empty list means installable."""
        problems: list[str] = []
        if self.display == "browser":
            problems.append("display 'browser' is not installable; use 'standalone'")
        sizes = [icon.max_dimension for icon in self.icons]
        if not any(
            size >= 192 or icon.sizes == "any" for size, icon in zip(sizes, self.icons, strict=True)
        ):
            problems.append("an icon of at least 192x192 is required for installability")
        if not any(size >= 512 for size in sizes):
            problems.append("an icon of at least 512x512 is recommended (splash screens)")
        if self.icons and not any("maskable" in icon.purpose for icon in self.icons):
            problems.append("no maskable icon: Android may letterbox the icon")
        if len(self.short_name or "") > 12:
            problems.append("short_name longer than 12 characters may be truncated on home screens")
        if len(self.name) > 45:
            problems.append("name longer than 45 characters may be truncated in install prompts")
        return problems

    @property
    def installable(self) -> bool:
        return not any("required" in w or "not installable" in w for w in self.warnings())

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "name": self.name,
            "short_name": self.short_name,
            "start_url": self.start_url,
            "display": self.display,
            "orientation": self.orientation,
            "theme_color": self.theme_color,
            "background_color": self.background_color,
            "lang": self.lang,
            "dir": self.dir,
            "icons": [icon.to_dict() for icon in self.icons],
        }
        if self.description:
            data["description"] = self.description
        if self.scope:
            data["scope"] = self.scope
        if self.id:
            data["id"] = self.id
        if self.categories:
            data["categories"] = list(self.categories)
        return data

    def to_json(self, *, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False) + "\n"


def manifest_json(**kwargs: Any) -> str:
    """Shortcut: ``manifest_json(name="My App", icons=[...])`` -> JSON text."""
    return Manifest(**kwargs).to_json()


def validate_manifest(data: Any) -> list[str]:
    """Validate a parsed manifest dict; return a list of problems ([] = valid)."""
    if not isinstance(data, dict):
        return ["manifest must be a JSON object"]
    problems: list[str] = []
    if not str(data.get("name") or data.get("short_name") or "").strip():
        problems.append("name (or short_name) is required")
    display = data.get("display", "browser")
    if display not in DISPLAY_MODES:
        problems.append(f"display must be one of {DISPLAY_MODES}, got {display!r}")
    for key in ("theme_color", "background_color"):
        if key in data:
            try:
                validate_color(str(data[key]), key)
            except ValueError as exc:
                problems.append(str(exc))
    icons = data.get("icons", [])
    if not isinstance(icons, list):
        problems.append("icons must be a list")
        icons = []
    parsed: list[Icon] = []
    for index, raw in enumerate(icons):
        if not isinstance(raw, dict) or "src" not in raw:
            problems.append(f"icons[{index}] must be an object with a src")
            continue
        try:
            parsed.append(
                Icon(
                    src=str(raw["src"]),
                    sizes=str(raw.get("sizes", "any")),
                    type=str(raw.get("type", "image/png")),
                    purpose=str(raw.get("purpose", "any")),
                )
            )
        except ValueError as exc:
            problems.append(f"icons[{index}]: {exc}")
    if data.get("start_url") is not None:
        try:
            _validate_url(str(data["start_url"]), "start_url")
        except ValueError as exc:
            problems.append(str(exc))
    if not problems and parsed:
        probe = Manifest(
            name=str(data.get("name") or data.get("short_name")),
            short_name=str(data.get("short_name") or data.get("name")),
            display=str(display),
            icons=parsed,
        )
        problems.extend(w for w in probe.warnings() if "required" in w)
    elif not parsed:
        problems.append("an icon of at least 192x192 is required for installability")
    return problems
