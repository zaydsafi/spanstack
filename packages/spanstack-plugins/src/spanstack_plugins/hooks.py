# Hook registry + per-plugin context with permission enforcement.
#
# Error isolation: a handler that raises is logged (and recorded in
# ``HookRegistry.errors``) and the remaining handlers still run; ``emit``
# never propagates a plugin exception into the host.
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from spanstack_plugins.manifest import HOOKS, PluginManifest, normalize_permission

__all__ = [
    "HOOK_CAPABILITIES",
    "HookError",
    "HookRegistry",
    "PermissionDenied",
    "PluginContext",
]

logger = logging.getLogger("spanstack.plugins")

#: Hooks that additionally require a declared+granted capability.
HOOK_CAPABILITIES: dict[str, str] = {
    "admin.widgets": "admin",
    "model.before_save": "database",
    "model.after_save": "database",
    "model.before_delete": "database",
    "model.after_delete": "database",
}


class HookError(ValueError):
    """Unknown hook, or a hook the plugin did not declare."""


class PermissionDenied(PermissionError):
    """Plugin requested a capability it did not declare / was not granted."""


@dataclass
class _Handler:
    plugin: str
    hook: str
    handler: Callable[..., Any]
    priority: int = 0
    sequence: int = 0


@dataclass
class HookRegistry:
    """Priority-ordered handlers (lower priority number runs first)."""

    _handlers: list[_Handler] = field(default_factory=list)
    _sequence: int = 0
    errors: list[dict[str, Any]] = field(default_factory=list)

    def register(
        self,
        plugin: str,
        hook: str,
        handler: Callable[..., Any],
        priority: int = 0,
    ) -> None:
        if hook not in HOOKS:
            raise HookError(f"unknown hook {hook!r} (known: {', '.join(HOOKS)})")
        if not callable(handler):
            raise HookError(f"handler for {hook!r} is not callable")
        self._sequence += 1
        self._handlers.append(_Handler(plugin, hook, handler, int(priority), self._sequence))

    def unregister_plugin(self, plugin: str) -> int:
        before = len(self._handlers)
        self._handlers = [h for h in self._handlers if h.plugin != plugin]
        return before - len(self._handlers)

    def handlers_for(self, hook: str) -> list[_Handler]:
        return sorted(
            (h for h in self._handlers if h.hook == hook),
            key=lambda h: (h.priority, h.sequence),
        )

    def registered(self, plugin: str | None = None) -> list[dict[str, Any]]:
        return [
            {"plugin": h.plugin, "hook": h.hook, "priority": h.priority}
            for h in sorted(self._handlers, key=lambda h: (h.hook, h.priority, h.sequence))
            if plugin is None or h.plugin == plugin
        ]

    def emit(self, hook: str, *args: Any, **kwargs: Any) -> list[Any]:
        """Run handlers for ``hook``; broken plugins are isolated, not fatal."""
        if hook not in HOOKS:
            raise HookError(f"unknown hook {hook!r} (known: {', '.join(HOOKS)})")
        results: list[Any] = []
        for entry in self.handlers_for(hook):
            try:
                results.append(entry.handler(*args, **kwargs))
            except Exception as exc:  # noqa: BLE001 - plugin error isolation
                logger.exception("plugin %s hook %s failed: %s", entry.plugin, hook, exc)
                self.errors.append(
                    {"plugin": entry.plugin, "hook": hook, "error": f"{type(exc).__name__}: {exc}"}
                )
        return results


class PluginContext:
    """What a plugin's ``register(ctx)`` receives.

    ``ctx.on(hook, handler, priority=0, capability=None)`` registers a
    handler; the hook must be declared in the manifest and any required
    capability (the hook's own, or an explicit ``capability=``) must be
    both declared in the manifest and granted by the host, otherwise
    :class:`PermissionDenied` is raised at registration time.
    ``ctx.require(capability)`` performs the same check on demand.
    ``ctx.settings`` is the plugin's persisted settings dict (mutate via
    ``ctx.set_setting`` so it is saved).
    """

    def __init__(
        self,
        manifest: PluginManifest,
        registry: HookRegistry,
        granted: set[str],
        settings: dict[str, Any],
        save_settings: Callable[[dict[str, Any]], None] | None = None,
        log: logging.Logger | None = None,
    ) -> None:
        self.manifest = manifest
        self.name = manifest.name
        self.registry = registry
        self.granted = frozenset(granted)
        self.settings = settings
        self._save_settings = save_settings
        self.log = log or logging.getLogger(f"spanstack.plugins.{manifest.name}")

    def require(self, capability: str) -> None:
        wanted = normalize_permission(capability)
        if wanted not in self.manifest.permissions:
            raise PermissionDenied(
                f"plugin {self.name} requested undeclared capability {wanted!r}; "
                f"declare it in plugin.json permissions"
            )
        if wanted not in self.granted:
            raise PermissionDenied(
                f"plugin {self.name} was not granted capability {wanted!r} by the host"
            )

    def has(self, capability: str) -> bool:
        wanted = normalize_permission(capability)
        return wanted in self.manifest.permissions and wanted in self.granted

    def on(
        self,
        hook: str,
        handler: Callable[..., Any],
        priority: int = 0,
        capability: str | None = None,
    ) -> Callable[..., Any]:
        if hook not in HOOKS:
            raise HookError(f"unknown hook {hook!r} (known: {', '.join(HOOKS)})")
        if hook not in self.manifest.hooks:
            raise HookError(
                f"plugin {self.name} registered undeclared hook {hook!r}; "
                f"declare it in plugin.json hooks"
            )
        required = capability or HOOK_CAPABILITIES.get(hook)
        if required:
            self.require(required)
        self.registry.register(self.name, hook, handler, priority)
        return handler

    def set_setting(self, key: str, value: Any) -> None:
        self.settings[key] = value
        if self._save_settings is not None:
            self._save_settings(dict(self.settings))
