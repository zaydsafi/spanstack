# Plugin manifest: ``plugin.json`` or ``plugin.toml`` in the plugin root.
#
# Example (JSON)::
#
#     {
#       "name": "hello-world", "version": "1.0.0", "author": "Hasas Tech",
#       "description": "Greets on startup",
#       "permissions": ["filesystem"],
#       "compatibility": {"spanstack": ">=0.11.0,<1.0.0", "python": ">=3.11"},
#       "hooks": ["app.startup", "cli.commands"],
#       "dependencies": {"audit-logger": "^1.0.0"},
#       "entrypoint": "plugin:register",
#       "category": "utilities", "keywords": ["hello"],
#       "settings": {"greeting": "Hello"}
#     }
#
# ``entrypoint`` is ``module:attribute`` (module = a .py file in the plugin
# root, without suffix) or ``file.py:attribute``.  The attribute is called
# with a PluginContext; it may instead be an object with ``register(ctx)``
# and optional ``teardown(ctx)``.
from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from spanstack_plugins.version import Version, satisfies, validate_range

__all__ = [
    "HOOKS",
    "PERMISSIONS",
    "ManifestError",
    "PluginManifest",
    "find_manifest",
    "load_manifest",
    "normalize_permission",
]

#: Capability permissions a plugin may declare (host grants a subset).
PERMISSIONS = ("network", "filesystem", "database", "admin")
_PERMISSION_ALIASES = {"db": "database", "fs": "filesystem", "net": "network"}

#: Every hook name the host knows about.  A plugin may only register
#: handlers for hooks it declares here in its manifest.
HOOKS = (
    "app.startup",
    "app.shutdown",
    "request.before",
    "request.after",
    "model.before_save",
    "model.after_save",
    "model.before_delete",
    "model.after_delete",
    "cli.commands",
    "studio.panels",
    "visual.components",
    "ai.tools",
    "admin.widgets",
)

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


class ManifestError(ValueError):
    """Manifest is missing, unparsable or invalid (carries all problems)."""

    def __init__(self, problems: list[str] | str) -> None:
        self.problems = [problems] if isinstance(problems, str) else list(problems)
        super().__init__("; ".join(self.problems))


def normalize_permission(name: str) -> str:
    lowered = str(name).strip().lower()
    return _PERMISSION_ALIASES.get(lowered, lowered)


@dataclass
class PluginManifest:
    name: str
    version: str
    author: str = ""
    description: str = ""
    permissions: tuple[str, ...] = ()
    compatibility: dict[str, str] = field(default_factory=dict)
    hooks: tuple[str, ...] = ()
    dependencies: dict[str, str] = field(default_factory=dict)
    entrypoint: str = "plugin:register"
    category: str = "utilities"
    keywords: tuple[str, ...] = ()
    settings: dict[str, Any] = field(default_factory=dict)
    homepage: str = ""
    license: str = "MIT"

    @classmethod
    def from_dict(cls, data: Any) -> PluginManifest:
        if not isinstance(data, dict):
            raise ManifestError("manifest must be a JSON/TOML object")
        # Accept a [plugin] table wrapper (TOML style).
        if isinstance(data.get("plugin"), dict) and "name" not in data:
            data = {**data["plugin"], **{k: v for k, v in data.items() if k != "plugin"}}
        problems: list[str] = []

        name = str(data.get("name") or "").strip().lower()
        if not _NAME_RE.match(name):
            problems.append(f"name {name!r} must be a slug (lowercase letters, digits, dashes)")
        version = str(data.get("version") or "").strip()
        try:
            Version.parse(version)
        except ValueError:
            problems.append(f"version {version!r} is not a semantic version")

        raw_permissions = data.get("permissions") or []
        if not isinstance(raw_permissions, (list, tuple)):
            problems.append("permissions must be a list")
            raw_permissions = []
        permissions: list[str] = []
        for raw in raw_permissions:
            permission = normalize_permission(str(raw))
            if permission not in PERMISSIONS:
                problems.append(f"unknown permission {raw!r} (known: {', '.join(PERMISSIONS)})")
            elif permission not in permissions:
                permissions.append(permission)

        raw_hooks = data.get("hooks") or []
        if not isinstance(raw_hooks, (list, tuple)):
            problems.append("hooks must be a list")
            raw_hooks = []
        hooks: list[str] = []
        for raw in raw_hooks:
            hook = str(raw).strip()
            if hook not in HOOKS:
                problems.append(f"unknown hook {hook!r} (known: {', '.join(HOOKS)})")
            elif hook not in hooks:
                hooks.append(hook)

        compatibility: dict[str, str] = {}
        raw_compat = data.get("compatibility") or {}
        if isinstance(raw_compat, str):
            raw_compat = {"spanstack": raw_compat}
        if not isinstance(raw_compat, dict):
            problems.append("compatibility must be an object or a range string")
            raw_compat = {}
        for key, value in raw_compat.items():
            try:
                validate_range(str(value))
                compatibility[str(key)] = str(value)
            except ValueError as exc:
                problems.append(f"compatibility[{key!r}]: {exc}")

        dependencies: dict[str, str] = {}
        raw_deps = data.get("dependencies") or {}
        if not isinstance(raw_deps, dict):
            problems.append("dependencies must be an object of name -> version range")
            raw_deps = {}
        for dep_name, dep_range in raw_deps.items():
            dep = str(dep_name).strip().lower()
            if not _NAME_RE.match(dep):
                problems.append(f"dependency name {dep_name!r} is not a valid slug")
                continue
            if dep == name:
                problems.append("a plugin cannot depend on itself")
                continue
            try:
                validate_range(str(dep_range))
                dependencies[dep] = str(dep_range)
            except ValueError as exc:
                problems.append(f"dependency {dep!r}: {exc}")

        entrypoint = str(data.get("entrypoint") or "plugin:register").strip()
        if ":" not in entrypoint or not all(entrypoint.split(":", 1)):
            problems.append(f"entrypoint {entrypoint!r} must look like 'plugin:register'")

        settings = data.get("settings") or {}
        if not isinstance(settings, dict):
            problems.append("settings must be an object of default values")
            settings = {}
        keywords = data.get("keywords") or []
        if not isinstance(keywords, (list, tuple)):
            problems.append("keywords must be a list")
            keywords = []

        if problems:
            raise ManifestError(problems)
        return cls(
            name=name,
            version=version,
            author=str(data.get("author") or ""),
            description=str(data.get("description") or ""),
            permissions=tuple(permissions),
            compatibility=compatibility,
            hooks=tuple(hooks),
            dependencies=dependencies,
            entrypoint=entrypoint,
            category=str(data.get("category") or "utilities").strip().lower(),
            keywords=tuple(str(k) for k in keywords),
            settings=dict(settings),
            homepage=str(data.get("homepage") or ""),
            license=str(data.get("license") or "MIT"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "author": self.author,
            "description": self.description,
            "permissions": list(self.permissions),
            "compatibility": dict(self.compatibility),
            "hooks": list(self.hooks),
            "dependencies": dict(self.dependencies),
            "entrypoint": self.entrypoint,
            "category": self.category,
            "keywords": list(self.keywords),
            "settings": dict(self.settings),
            "homepage": self.homepage,
            "license": self.license,
        }

    def check_compatibility(self, spanstack_version: str) -> None:
        """Raise ManifestError when this plugin rejects ``spanstack_version``."""
        wanted = self.compatibility.get("spanstack")
        # Host prereleases (0.11.0-alpha) satisfy ranges written against
        # their core version (>=0.11.0) unless the range names a prerelease.
        host = spanstack_version if "-" in (wanted or "") else spanstack_version.split("-")[0]
        if wanted and not satisfies(host, wanted):
            raise ManifestError(
                f"plugin {self.name} {self.version} requires spanstack {wanted}, "
                f"host is {spanstack_version}"
            )


def find_manifest(directory: Path | str) -> Path | None:
    root = Path(directory)
    for candidate in ("plugin.json", "plugin.toml", "spanstack-plugin.json"):
        path = root / candidate
        if path.is_file():
            return path
    return None


def load_manifest(directory: Path | str) -> PluginManifest:
    """Load + validate the manifest in a plugin directory (or a file path)."""
    path = Path(directory)
    if path.is_dir():
        found = find_manifest(path)
        if found is None:
            raise ManifestError(f"no plugin.json/plugin.toml in {path}")
        path = found
    if not path.is_file():
        raise ManifestError(f"manifest not found: {path}")
    try:
        if path.suffix == ".toml":
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        else:
            data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, tomllib.TOMLDecodeError) as exc:
        raise ManifestError(f"cannot parse {path.name}: {exc}") from exc
    return PluginManifest.from_dict(data)
