# Plugin generator behind ``spanstack make:plugin <name>`` (CLI wiring is the
# parent's; this function does the scaffolding and returns the new path).
from __future__ import annotations

import json
import re
from pathlib import Path

from spanstack_plugins.manifest import HOOKS, PERMISSIONS, ManifestError, normalize_permission

__all__ = ["make_plugin"]

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")

_PLUGIN_PY = '''"""{title} — a Spanstack plugin.

``register(ctx)`` runs when the plugin is enabled.  Register hook
handlers with ``ctx.on(...)``; only hooks declared in plugin.json may be
registered, and capabilities must be declared there too.
"""


def register(ctx):
    greeting = ctx.settings.get("greeting", "Hello")

    def on_startup(app=None):
        ctx.log.info("%s from %s", greeting, ctx.name)
        return f"{{greeting}} from {{ctx.name}}"

    ctx.on("app.startup", on_startup)
'''

_README = """# {title}

A Spanstack plugin generated with `spanstack make:plugin {name}`.

- `plugin.json` — manifest (name, version, permissions, hooks, dependencies)
- `plugin.py` — `register(ctx)` entrypoint; add hook handlers there

Publish it to a registry with `spanstack package publish .` and install it
elsewhere with `spanstack package install {name}`. See
`docs/plugins-registry.md` in the Spanstack repository.
"""


def make_plugin(
    path: Path | str,
    name: str,
    author: str = "",
    description: str = "",
    category: str = "utilities",
    permissions: list[str] | tuple[str, ...] = (),
    hooks: list[str] | tuple[str, ...] = ("app.startup",),
    version: str = "0.1.0",
) -> Path:
    """Scaffold ``<path>/<name>/`` with plugin.json, plugin.py and README.

    Refuses to overwrite an existing directory.  Returns the plugin path.
    """
    slug = str(name).strip().lower()
    if not _NAME_RE.match(slug):
        raise ManifestError(f"plugin name {name!r} must be a slug (a-z, 0-9, dashes)")
    normalized = [normalize_permission(p) for p in permissions]
    unknown = [p for p in normalized if p not in PERMISSIONS]
    if unknown:
        raise ManifestError(f"unknown permissions: {', '.join(unknown)}")
    unknown_hooks = [h for h in hooks if h not in HOOKS]
    if unknown_hooks:
        raise ManifestError(f"unknown hooks: {', '.join(unknown_hooks)}")
    target = Path(path) / slug
    if target.exists():
        raise FileExistsError(f"plugin directory already exists: {target}")
    target.mkdir(parents=True)
    title = slug.replace("-", " ").title()
    manifest = {
        "name": slug,
        "version": version,
        "author": author,
        "description": description or f"{title} plugin for Spanstack",
        "permissions": normalized,
        "compatibility": {"spanstack": ">=0.11.0,<1.0.0", "python": ">=3.11"},
        "hooks": list(hooks),
        "dependencies": {},
        "entrypoint": "plugin:register",
        "category": category,
        "keywords": [],
        "settings": {"greeting": "Hello"},
    }
    (target / "plugin.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    (target / "plugin.py").write_text(_PLUGIN_PY.format(title=title), encoding="utf-8")
    (target / "README.md").write_text(_README.format(title=title, name=slug), encoding="utf-8")
    return target
