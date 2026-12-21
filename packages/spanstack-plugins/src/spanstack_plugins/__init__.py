"""Spanstack plugin system (Milestone 12): manifest, discovery, lifecycle,
priority hooks with error isolation, and declared/granted permissions.

Stdlib-only and standalone.  See ``docs/plugins-registry.md``.
"""

from spanstack_plugins.generator import make_plugin
from spanstack_plugins.hooks import (
    HOOK_CAPABILITIES,
    HookError,
    HookRegistry,
    PermissionDenied,
    PluginContext,
)
from spanstack_plugins.manager import (
    ENTRY_POINT_GROUP,
    PluginError,
    PluginManager,
    discover_entry_points,
    discover_local,
    plugin_disable,
    plugin_enable,
    plugin_list,
)
from spanstack_plugins.manifest import (
    HOOKS,
    PERMISSIONS,
    ManifestError,
    PluginManifest,
    find_manifest,
    load_manifest,
)
from spanstack_plugins.version import Version, satisfies

__version__ = "0.22.0-alpha"

__all__ = [
    "ENTRY_POINT_GROUP",
    "HOOKS",
    "HOOK_CAPABILITIES",
    "PERMISSIONS",
    "HookError",
    "HookRegistry",
    "ManifestError",
    "PermissionDenied",
    "PluginContext",
    "PluginError",
    "PluginManager",
    "PluginManifest",
    "Version",
    "__version__",
    "discover_entry_points",
    "discover_local",
    "find_manifest",
    "load_manifest",
    "make_plugin",
    "plugin_disable",
    "plugin_enable",
    "plugin_list",
    "satisfies",
]
