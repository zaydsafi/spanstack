# Plugin lifecycle: install / enable / disable / uninstall / upgrade.
#
# Layout inside a project directory::
#
#     <project>/plugins/<name>/...        installed plugin files
#     <project>/.spanstack/plugins-state.json  enabled flags, granted
#                                           permissions, settings (atomic)
#
# Installs stage into a temp directory first and only move into place
# after the manifest validates; upgrades keep the previous copy until the
# new one is in place (and re-enabled, when it was enabled), so a failed
# upgrade rolls back to the working version with its state intact.
from __future__ import annotations

import importlib
import importlib.metadata
import importlib.util
import json
import logging
import shutil
import sys
import tempfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from spanstack_plugins.hooks import HookError, HookRegistry, PermissionDenied, PluginContext
from spanstack_plugins.manifest import ManifestError, PluginManifest, find_manifest, load_manifest

__all__ = [
    "ENTRY_POINT_GROUP",
    "PluginError",
    "PluginManager",
    "discover_entry_points",
    "discover_local",
    "plugin_disable",
    "plugin_enable",
    "plugin_list",
]

logger = logging.getLogger("spanstack.plugins")

ENTRY_POINT_GROUP = "spanstack.plugins"
HOST_VERSION = "0.14.0-alpha"
_IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".git", ".spanstack")


class PluginError(RuntimeError):
    """Lifecycle failure (unknown plugin, duplicate install, load error)."""


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with open(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, sort_keys=True)
            handle.write("\n")
        Path(tmp_name).replace(path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def _safe_extract(archive: Path, target: Path) -> None:
    with zipfile.ZipFile(archive) as bundle:
        for info in bundle.infolist():
            destination = (target / info.filename).resolve()
            if target.resolve() not in destination.parents and destination != target.resolve():
                raise PluginError(f"unsafe path in plugin archive: {info.filename!r}")
        bundle.extractall(target)


def _stage_source(source: Path, staging: Path) -> Path:
    """Copy/extract ``source`` into staging; return the plugin root inside."""
    if source.is_dir():
        shutil.copytree(source, staging, ignore=_IGNORE)
        root = staging
    elif source.is_file() and zipfile.is_zipfile(source):
        staging.mkdir(parents=True)
        _safe_extract(source, staging)
        root = staging
    else:
        raise PluginError(f"plugin source must be a directory or .zip file: {source}")
    if find_manifest(root) is None:
        # Archives often wrap everything in one top-level folder.
        children = [child for child in root.iterdir() if child.is_dir()]
        wrapped = [child for child in children if find_manifest(child) is not None]
        if len(wrapped) == 1:
            return wrapped[0]
    return root


def discover_local(directory: Path | str) -> list[dict[str, Any]]:
    """Scan a directory for plugin folders; invalid ones are reported."""
    root = Path(directory)
    found: list[dict[str, Any]] = []
    if not root.is_dir():
        return found
    for child in sorted(root.iterdir()):
        if not child.is_dir() or find_manifest(child) is None:
            continue
        try:
            manifest = load_manifest(child)
            found.append(
                {
                    "name": manifest.name,
                    "version": manifest.version,
                    "path": str(child),
                    "source": "local",
                    "manifest": manifest.to_dict(),
                }
            )
        except ManifestError as exc:
            found.append(
                {"name": child.name, "path": str(child), "source": "local", "error": str(exc)}
            )
    return found


def discover_entry_points(group: str = ENTRY_POINT_GROUP) -> list[dict[str, Any]]:
    """Discover plugins advertised via ``spanstack.plugins`` entry points.

    The entry point target may be a manifest dict, a PluginManifest, a
    callable returning either, or a module with a ``MANIFEST`` attribute.
    Broken entry points are reported, never fatal.
    """
    found: list[dict[str, Any]] = []
    try:
        entry_points = importlib.metadata.entry_points(group=group)
    except Exception as exc:  # noqa: BLE001 - discovery must not crash the host
        return [{"name": group, "source": "entry-point", "error": str(exc)}]
    for entry_point in entry_points:
        try:
            target = entry_point.load()
            if callable(target) and not isinstance(target, dict):
                target = target()
            if hasattr(target, "MANIFEST"):
                target = target.MANIFEST
            manifest = (
                target if isinstance(target, PluginManifest) else PluginManifest.from_dict(target)
            )
            found.append(
                {
                    "name": manifest.name,
                    "version": manifest.version,
                    "path": None,
                    "source": "entry-point",
                    "entry_point": entry_point.name,
                    "manifest": manifest.to_dict(),
                }
            )
        except Exception as exc:  # noqa: BLE001 - reported, not fatal
            found.append(
                {
                    "name": entry_point.name,
                    "source": "entry-point",
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
    return found


class PluginManager:
    """Owns one project's installed plugins and their hook registrations.

    ``granted_permissions`` is the host grant set: a plugin only receives
    capabilities that are both declared in its manifest and in this set.
    ``None`` (the development default) grants everything declared; a
    production host should pass an explicit set.
    """

    def __init__(
        self,
        project_dir: Path | str,
        granted_permissions: set[str] | None = None,
        spanstack_version: str = HOST_VERSION,
        hooks: HookRegistry | None = None,
    ) -> None:
        self.project_dir = Path(project_dir)
        self.plugins_dir = self.project_dir / "plugins"
        self.state_file = self.project_dir / ".spanstack" / "plugins-state.json"
        self.granted_permissions = granted_permissions
        self.spanstack_version = spanstack_version
        self.hooks = hooks or HookRegistry()
        self._loaded: dict[str, Any] = {}  # name -> entrypoint object/callable
        self._contexts: dict[str, PluginContext] = {}

    # -- state ---------------------------------------------------------------
    def _read_state(self) -> dict[str, Any]:
        if self.state_file.is_file():
            try:
                data = json.loads(self.state_file.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("plugins"), dict):
                    return data
            except ValueError:
                logger.warning("corrupt plugin state file %s; starting empty", self.state_file)
        return {"plugins": {}}

    def _write_state(self, state: dict[str, Any]) -> None:
        _atomic_write_json(self.state_file, state)

    def _grants_for(self, manifest: PluginManifest) -> set[str]:
        declared = set(manifest.permissions)
        if self.granted_permissions is None:
            return declared
        return declared & set(self.granted_permissions)

    # -- queries ---------------------------------------------------------------
    def list_installed(self) -> list[dict[str, Any]]:
        state = self._read_state()["plugins"]
        installed = []
        for name in sorted(state):
            entry = dict(state[name])
            entry["name"] = name
            entry["enabled"] = bool(entry.get("enabled"))
            entry["loaded"] = name in self._loaded
            installed.append(entry)
        return installed

    def get(self, name: str) -> dict[str, Any] | None:
        for entry in self.list_installed():
            if entry["name"] == name:
                return entry
        return None

    def manifest_of(self, name: str) -> PluginManifest:
        directory = self.plugins_dir / name
        if not directory.is_dir():
            raise PluginError(f"plugin {name!r} is not installed")
        return load_manifest(directory)

    def settings(self, name: str) -> dict[str, Any]:
        entry = self.get(name)
        if entry is None:
            raise PluginError(f"plugin {name!r} is not installed")
        return dict(entry.get("settings") or {})

    def set_setting(self, name: str, key: str, value: Any) -> dict[str, Any]:
        state = self._read_state()
        if name not in state["plugins"]:
            raise PluginError(f"plugin {name!r} is not installed")
        state["plugins"][name].setdefault("settings", {})[key] = value
        self._write_state(state)
        if name in self._contexts:
            self._contexts[name].settings[key] = value
        return dict(state["plugins"][name]["settings"])

    # -- install / upgrade -------------------------------------------------------
    def install(self, source: Path | str, enable: bool = False) -> dict[str, Any]:
        """Install a plugin directory/.zip; rolls back cleanly on failure."""
        source_path = Path(source)
        if not source_path.exists():
            raise PluginError(f"plugin source not found: {source_path}")
        self.plugins_dir.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(dir=self.plugins_dir, prefix=".staging-"))
        try:
            root = _stage_source(source_path, staging / "payload")
            manifest = load_manifest(root)
            manifest.check_compatibility(self.spanstack_version)
            state = self._read_state()
            if manifest.name in state["plugins"]:
                raise PluginError(
                    f"plugin {manifest.name!r} is already installed (use upgrade to replace it)"
                )
            destination = self.plugins_dir / manifest.name
            if destination.exists():
                raise PluginError(f"plugin directory already exists: {destination}")
            shutil.move(str(root), str(destination))
            state["plugins"][manifest.name] = {
                "version": manifest.version,
                "author": manifest.author,
                "description": manifest.description,
                "category": manifest.category,
                "permissions": list(manifest.permissions),
                "granted": sorted(self._grants_for(manifest)),
                "hooks": list(manifest.hooks),
                "dependencies": dict(manifest.dependencies),
                "enabled": False,
                "settings": dict(manifest.settings),
                "installed_at": datetime.now(UTC).isoformat(),
                "source": str(source_path),
            }
            try:
                self._write_state(state)
                if enable:
                    self.enable(manifest.name)
            except BaseException:
                # Roll back the whole install, state included.
                self.hooks.unregister_plugin(manifest.name)
                self._loaded.pop(manifest.name, None)
                self._contexts.pop(manifest.name, None)
                shutil.rmtree(destination, ignore_errors=True)
                state = self._read_state()
                state["plugins"].pop(manifest.name, None)
                self._write_state(state)
                raise
            return self.get(manifest.name) or {}
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    def upgrade(self, source: Path | str) -> dict[str, Any]:
        """Replace an installed plugin, rolling back if the new one fails."""
        source_path = Path(source)
        if not source_path.exists():
            raise PluginError(f"plugin source not found: {source_path}")
        self.plugins_dir.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(dir=self.plugins_dir, prefix=".staging-"))
        try:
            root = _stage_source(source_path, staging / "payload")
            manifest = load_manifest(root)
            manifest.check_compatibility(self.spanstack_version)
            state = self._read_state()
            previous = state["plugins"].get(manifest.name)
            if previous is None:
                raise PluginError(f"plugin {manifest.name!r} is not installed (use install first)")
            was_enabled = bool(previous.get("enabled"))
            destination = self.plugins_dir / manifest.name
            backup = staging / "backup"
            if was_enabled:
                self.disable(manifest.name)
            if destination.exists():
                shutil.move(str(destination), str(backup))
            try:
                shutil.move(str(root), str(destination))
                entry = dict(previous)
                entry.update(
                    version=manifest.version,
                    author=manifest.author,
                    description=manifest.description,
                    category=manifest.category,
                    permissions=list(manifest.permissions),
                    granted=sorted(self._grants_for(manifest)),
                    hooks=list(manifest.hooks),
                    dependencies=dict(manifest.dependencies),
                    enabled=False,
                    settings={**manifest.settings, **(previous.get("settings") or {})},
                    upgraded_at=datetime.now(UTC).isoformat(),
                    source=str(source_path),
                )
                state = self._read_state()
                state["plugins"][manifest.name] = entry
                self._write_state(state)
                if was_enabled:
                    self.enable(manifest.name)
            except BaseException:
                # Roll back: restore previous files + state, re-enable.
                self.hooks.unregister_plugin(manifest.name)
                self._loaded.pop(manifest.name, None)
                self._contexts.pop(manifest.name, None)
                shutil.rmtree(destination, ignore_errors=True)
                if backup.exists():
                    shutil.move(str(backup), str(destination))
                state = self._read_state()
                state["plugins"][manifest.name] = previous
                self._write_state(state)
                if was_enabled:
                    try:
                        self.enable(manifest.name)
                    except Exception:  # noqa: BLE001 - rollback best effort
                        logger.exception("rollback re-enable of %s failed", manifest.name)
                raise
            return self.get(manifest.name) or {}
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    def uninstall(self, name: str) -> dict[str, Any]:
        state = self._read_state()
        if name not in state["plugins"]:
            raise PluginError(f"plugin {name!r} is not installed")
        if name in self._loaded:
            self.disable(name)
        shutil.rmtree(self.plugins_dir / name, ignore_errors=True)
        state = self._read_state()
        removed = state["plugins"].pop(name)
        self._write_state(state)
        return {"name": name, "version": removed.get("version"), "uninstalled": True}

    def register_installed(self, name: str, source: str = "") -> dict[str, Any]:
        """Adopt plugin files already present in ``plugins/<name>`` (e.g.
        extracted by the registry client) into the state file."""
        if self.get(name) is not None:
            return self.get(name) or {}
        manifest = self.manifest_of(name)
        state = self._read_state()
        state["plugins"][name] = {
            "version": manifest.version,
            "author": manifest.author,
            "description": manifest.description,
            "category": manifest.category,
            "permissions": list(manifest.permissions),
            "granted": sorted(self._grants_for(manifest)),
            "hooks": list(manifest.hooks),
            "dependencies": dict(manifest.dependencies),
            "enabled": False,
            "settings": dict(manifest.settings),
            "installed_at": datetime.now(UTC).isoformat(),
            "source": source,
        }
        self._write_state(state)
        return self.get(name) or {}

    # -- enable / disable ----------------------------------------------------------
    def _load_entrypoint(self, manifest: PluginManifest) -> Any:
        module_name, _, attribute = manifest.entrypoint.partition(":")
        filename = module_name if module_name.endswith(".py") else f"{module_name}.py"
        module_path = self.plugins_dir / manifest.name / filename
        if not module_path.is_file():
            raise PluginError(f"plugin {manifest.name} entrypoint file not found: {filename}")
        unique = f"spanstack_plugin_{manifest.name.replace('-', '_')}"
        spec = importlib.util.spec_from_file_location(unique, module_path)
        if spec is None or spec.loader is None:
            raise PluginError(f"cannot load plugin {manifest.name} from {module_path}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[unique] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            sys.modules.pop(unique, None)
            raise
        target = getattr(module, attribute, None)
        if target is None:
            raise PluginError(f"plugin {manifest.name} has no {attribute!r} in {filename}")
        return target

    def enable(self, name: str) -> dict[str, Any]:
        state = self._read_state()
        entry = state["plugins"].get(name)
        if entry is None:
            raise PluginError(f"plugin {name!r} is not installed")
        if name in self._loaded:
            return self.get(name) or {}
        manifest = self.manifest_of(name)
        if self.granted_permissions is not None:
            # An explicit host grant set is authoritative at enable time.
            granted = set(manifest.permissions) & set(self.granted_permissions)
        else:
            granted = set(entry.get("granted") or []) & set(manifest.permissions)
        settings = {**manifest.settings, **(entry.get("settings") or {})}

        def save_settings(values: dict[str, Any]) -> None:
            current = self._read_state()
            if name in current["plugins"]:
                current["plugins"][name]["settings"] = values
                self._write_state(current)

        context = PluginContext(manifest, self.hooks, granted, settings, save_settings)
        try:
            target = self._load_entrypoint(manifest)
            register = getattr(target, "register", None)
            if callable(register):
                register(context)
            elif callable(target):
                target(context)
            else:
                raise PluginError(f"plugin {name} entrypoint is not callable")
        except BaseException as exc:
            # A plugin that fails to register leaves no hooks behind.
            self.hooks.unregister_plugin(name)
            if isinstance(exc, (PluginError, PermissionDenied, HookError, ManifestError)):
                raise
            raise PluginError(f"plugin {name} failed to enable: {exc}") from exc
        self._loaded[name] = target
        self._contexts[name] = context
        state = self._read_state()
        state["plugins"][name]["enabled"] = True
        state["plugins"][name]["settings"] = settings
        self._write_state(state)
        return self.get(name) or {}

    def disable(self, name: str) -> dict[str, Any]:
        state = self._read_state()
        if name not in state["plugins"]:
            raise PluginError(f"plugin {name!r} is not installed")
        target = self._loaded.pop(name, None)
        context = self._contexts.pop(name, None)
        if target is not None:
            teardown = getattr(target, "teardown", None)
            if callable(teardown):
                try:
                    teardown(context)
                except Exception as exc:  # noqa: BLE001 - isolated like hooks
                    logger.exception("plugin %s teardown failed: %s", name, exc)
                    self.hooks.errors.append(
                        {"plugin": name, "hook": "teardown", "error": str(exc)}
                    )
        self.hooks.unregister_plugin(name)
        state = self._read_state()
        state["plugins"][name]["enabled"] = False
        self._write_state(state)
        return self.get(name) or {}

    def enable_all(self) -> list[dict[str, Any]]:
        """Enable every plugin marked enabled in state (host startup)."""
        results = []
        for entry in self.list_installed():
            if entry["enabled"] and entry["name"] not in self._loaded:
                try:
                    results.append(self.enable(entry["name"]))
                except PluginError as exc:
                    logger.error("could not enable plugin %s: %s", entry["name"], exc)
                    results.append({"name": entry["name"], "error": str(exc)})
        return results

    def discover(self, extra_dirs: list[Path | str] | None = None) -> list[dict[str, Any]]:
        """Local scan of the project plugins dir (+ extras) and entry points."""
        found = discover_local(self.plugins_dir)
        for directory in extra_dirs or []:
            found.extend(discover_local(directory))
        found.extend(discover_entry_points())
        return found


# -- CLI-friendly helpers (parent wires `spanstack plugin ...`) --------------------


def plugin_list(project_dir: Path | str) -> list[dict[str, Any]]:
    """``spanstack plugin list``: installed plugins with enabled/granted state."""
    return PluginManager(project_dir).list_installed()


def plugin_enable(
    project_dir: Path | str,
    name: str,
    granted_permissions: set[str] | None = None,
) -> dict[str, Any]:
    """``spanstack plugin enable <name>`` (validates registration, then exits)."""
    return PluginManager(project_dir, granted_permissions=granted_permissions).enable(name)


def plugin_disable(project_dir: Path | str, name: str) -> dict[str, Any]:
    """``spanstack plugin disable <name>``."""
    return PluginManager(project_dir).disable(name)
