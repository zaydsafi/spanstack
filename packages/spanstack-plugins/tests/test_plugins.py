# Plugin manifest, lifecycle, hooks, permissions, discovery (Milestone 12).
import json
from pathlib import Path

import pytest
from spanstack_plugins import (
    HookError,
    HookRegistry,
    ManifestError,
    PermissionDenied,
    PluginError,
    PluginManager,
    PluginManifest,
    discover_entry_points,
    discover_local,
    load_manifest,
    make_plugin,
    satisfies,
)

REPO = Path(__file__).resolve().parents[3]
SAMPLES = REPO / "examples" / "plugins"


def write_plugin(root: Path, name="demo", version="1.0.0", code=None, **manifest):
    directory = root / name
    directory.mkdir(parents=True, exist_ok=True)
    data = {
        "name": name,
        "version": version,
        "author": "Test",
        "description": "demo plugin",
        "permissions": [],
        "hooks": ["app.startup"],
        "entrypoint": "plugin:register",
        **manifest,
    }
    (directory / "plugin.json").write_text(json.dumps(data), encoding="utf-8")
    (directory / "plugin.py").write_text(
        code or "def register(ctx):\n    ctx.on('app.startup', lambda app=None: 'started')\n",
        encoding="utf-8",
    )
    return directory


# -- manifest -----------------------------------------------------------------


def test_manifest_valid_and_defaults():
    manifest = PluginManifest.from_dict({"name": "x-1", "version": "1.2.3"})
    assert manifest.entrypoint == "plugin:register"
    assert manifest.category == "utilities"
    assert manifest.to_dict()["name"] == "x-1"


def test_manifest_reports_all_problems():
    with pytest.raises(ManifestError) as caught:
        PluginManifest.from_dict(
            {
                "name": "Bad Name!",
                "version": "not-semver",
                "permissions": ["root"],
                "hooks": ["nope"],
                "dependencies": {"x": "=>1"},
                "entrypoint": "no-colon",
            }
        )
    problems = " ".join(caught.value.problems)
    for fragment in (
        "slug",
        "semantic version",
        "unknown permission",
        "unknown hook",
        "entrypoint",
    ):
        assert fragment in problems


def test_manifest_permission_alias_and_self_dependency():
    manifest = PluginManifest.from_dict(
        {"name": "a", "version": "1.0.0", "permissions": ["db", "fs"]}
    )
    assert manifest.permissions == ("database", "filesystem")
    with pytest.raises(ManifestError, match="depend on itself"):
        PluginManifest.from_dict({"name": "a", "version": "1.0.0", "dependencies": {"a": "*"}})


def test_manifest_toml_and_missing(tmp_path):
    directory = tmp_path / "toml-plugin"
    directory.mkdir()
    (directory / "plugin.toml").write_text(
        '[plugin]\nname = "toml-plugin"\nversion = "0.2.0"\n'
        'hooks = ["app.startup"]\n[plugin.dependencies]\n',
        encoding="utf-8",
    )
    assert load_manifest(directory).version == "0.2.0"
    with pytest.raises(ManifestError, match="no plugin.json"):
        load_manifest(tmp_path)


def test_compatibility_ranges():
    assert satisfies("1.4.0", "^1.2.0")
    assert not satisfies("2.0.0", "^1.2.0")
    assert satisfies("1.2.9", "~1.2.0")
    assert not satisfies("1.3.0", "~1.2.0")
    assert satisfies("0.11.0", ">=0.11.0,<1.0.0")
    assert satisfies("1.2.3", "1.2.x")
    manifest = PluginManifest.from_dict(
        {"name": "a", "version": "1.0.0", "compatibility": {"spanstack": ">=0.11.0"}}
    )
    manifest.check_compatibility("0.11.0-alpha")  # prerelease of the core
    with pytest.raises(ManifestError, match="requires spanstack"):
        manifest.check_compatibility("0.10.0")


# -- lifecycle ------------------------------------------------------------------


def test_install_enable_disable_uninstall(tmp_path):
    source = write_plugin(tmp_path / "src")
    manager = PluginManager(tmp_path / "project")
    entry = manager.install(source)
    assert entry["enabled"] is False
    assert (tmp_path / "project" / "plugins" / "demo" / "plugin.py").is_file()
    manager.enable("demo")
    assert manager.hooks.emit("app.startup") == ["started"]
    manager.disable("demo")
    assert manager.hooks.emit("app.startup") == []
    assert manager.get("demo")["enabled"] is False
    manager.uninstall("demo")
    assert manager.list_installed() == []
    assert not (tmp_path / "project" / "plugins" / "demo").exists()
    with pytest.raises(PluginError, match="not installed"):
        manager.enable("demo")


def test_install_duplicate_and_bad_source_roll_back(tmp_path):
    source = write_plugin(tmp_path / "src")
    manager = PluginManager(tmp_path / "project")
    manager.install(source)
    with pytest.raises(PluginError, match="already installed"):
        manager.install(source)
    broken = write_plugin(tmp_path / "broken", name="broken", version="bad")
    with pytest.raises(ManifestError):
        manager.install(broken)
    assert [e["name"] for e in manager.list_installed()] == ["demo"]
    assert not (tmp_path / "project" / "plugins" / "broken").exists()


def test_install_enable_failure_rolls_back(tmp_path):
    source = write_plugin(
        tmp_path / "src",
        code="def register(ctx):\n    raise RuntimeError('boom')\n",
    )
    manager = PluginManager(tmp_path / "project")
    with pytest.raises(PluginError, match="failed to enable"):
        manager.install(source, enable=True)
    assert manager.list_installed() == []
    assert not (tmp_path / "project" / "plugins" / "demo").exists()


def test_upgrade_and_rollback(tmp_path):
    manager = PluginManager(tmp_path / "project")
    manager.install(write_plugin(tmp_path / "v1"), enable=True)
    v2 = write_plugin(
        tmp_path / "v2",
        version="2.0.0",
        code="def register(ctx):\n    ctx.on('app.startup', lambda app=None: 'v2')\n",
    )
    entry = manager.upgrade(v2)
    assert entry["version"] == "2.0.0" and entry["enabled"] is True
    assert manager.hooks.emit("app.startup") == ["v2"]

    broken_v3 = write_plugin(
        tmp_path / "v3",
        version="3.0.0",
        code="def register(ctx):\n    raise RuntimeError('bad v3')\n",
    )
    with pytest.raises(PluginError, match="failed to enable"):
        manager.upgrade(broken_v3)
    # Rolled back: v2 files, state and hooks are working again.
    entry = manager.get("demo")
    assert entry["version"] == "2.0.0" and entry["enabled"] is True
    assert manager.hooks.emit("app.startup") == ["v2"]
    manifest = json.loads((tmp_path / "project" / "plugins" / "demo" / "plugin.json").read_text())
    assert manifest["version"] == "2.0.0"


def test_settings_persist(tmp_path):
    source = write_plugin(tmp_path / "src", settings={"greeting": "Hi", "count": 1})
    manager = PluginManager(tmp_path / "project")
    manager.install(source, enable=True)
    assert manager.settings("demo") == {"greeting": "Hi", "count": 1}
    manager.set_setting("demo", "count", 2)
    fresh = PluginManager(tmp_path / "project")
    assert fresh.settings("demo")["count"] == 2
    assert fresh.list_installed()[0]["enabled"] is True
    fresh.enable_all()
    assert fresh.hooks.emit("app.startup") == ["started"]


def test_zip_install_and_traversal_rejected(tmp_path):
    import zipfile

    source = write_plugin(tmp_path / "src")
    archive = tmp_path / "demo.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        for file in source.iterdir():
            bundle.write(file, f"demo/{file.name}")
    manager = PluginManager(tmp_path / "project")
    manager.install(archive, enable=True)
    assert manager.hooks.emit("app.startup") == ["started"]

    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil, "w") as bundle:
        bundle.writestr("../escape.py", "x = 1")
        bundle.writestr("plugin.json", json.dumps({"name": "evil", "version": "1.0.0"}))
    with pytest.raises(PluginError, match="unsafe path"):
        manager.install(evil)
    assert not (tmp_path / "project" / "escape.py").exists()


# -- hooks + permissions ----------------------------------------------------------


def test_hook_priority_and_error_isolation():
    registry = HookRegistry()
    calls = []
    registry.register("b", "app.startup", lambda: calls.append("b") or "b", priority=10)
    registry.register("bad", "app.startup", lambda: 1 / 0, priority=5)
    registry.register("a", "app.startup", lambda: calls.append("a") or "a", priority=-1)
    assert registry.emit("app.startup") == ["a", "b"]
    assert calls == ["a", "b"]
    assert registry.errors[0]["plugin"] == "bad"
    with pytest.raises(HookError, match="unknown hook"):
        registry.emit("nope")


def test_permission_denial_undeclared_and_ungranted(tmp_path):
    # Undeclared capability requested explicitly.
    source = write_plugin(
        tmp_path / "src",
        code=("def register(ctx):\n    ctx.on('app.startup', lambda: 'x', capability='network')\n"),
    )
    manager = PluginManager(tmp_path / "project")
    manager.install(source)
    with pytest.raises(PermissionDenied, match="undeclared capability"):
        manager.enable("demo")
    assert manager.hooks.registered() == []

    # Declared but not granted by the host (admin widget needs admin).
    admin_source = write_plugin(
        tmp_path / "admin-src",
        name="adminy",
        permissions=["admin"],
        hooks=["admin.widgets"],
        code="def register(ctx):\n    ctx.on('admin.widgets', lambda: {})\n",
    )
    restricted = PluginManager(tmp_path / "project2", granted_permissions=set())
    restricted.install(admin_source)
    with pytest.raises(PermissionDenied, match="not granted"):
        restricted.enable("adminy")
    allowed = PluginManager(tmp_path / "project2", granted_permissions={"admin"})
    allowed.enable("adminy")
    assert allowed.hooks.emit("admin.widgets") == [{}]


def test_undeclared_hook_registration_denied(tmp_path):
    source = write_plugin(
        tmp_path / "src",
        code="def register(ctx):\n    ctx.on('ai.tools', lambda: [])\n",
    )
    manager = PluginManager(tmp_path / "project")
    manager.install(source)
    with pytest.raises(HookError, match="undeclared hook"):
        manager.enable("demo")


# -- discovery + generator + samples ------------------------------------------------


def test_discovery_local_and_entry_points(tmp_path):
    write_plugin(tmp_path / "plugins", name="one")
    bad = tmp_path / "plugins" / "bad"
    bad.mkdir(parents=True)
    (bad / "plugin.json").write_text('{"name": "bad", "version": "x"}')
    found = discover_local(tmp_path / "plugins")
    by_name = {entry["name"]: entry for entry in found}
    assert by_name["one"]["version"] == "1.0.0"
    assert "error" in by_name["bad"]
    # No spanstack.plugins entry points installed in the test env: empty, no crash.
    assert discover_entry_points("spanstack.plugins.does-not-exist") == []


def test_make_plugin_scaffolds_installable_plugin(tmp_path):
    target = make_plugin(tmp_path / "plugins", "my-plugin", author="Salahuddin")
    assert (target / "plugin.json").is_file()
    assert (target / "plugin.py").is_file()
    assert (target / "README.md").is_file()
    with pytest.raises(FileExistsError):
        make_plugin(tmp_path / "plugins", "my-plugin")
    manager = PluginManager(tmp_path / "project")
    manager.install(target, enable=True)
    assert manager.hooks.emit("app.startup") == ["Hello from my-plugin"]


def test_sample_plugins_enable_and_fire(tmp_path):
    manager = PluginManager(tmp_path / "project")
    for sample in ("hello-world", "audit-logger", "custom-visual-component"):
        manager.install(SAMPLES / sample, enable=True)
    assert manager.hooks.emit("app.startup") == ["Hello from hello-world"]
    assert manager.hooks.emit("cli.commands")[0][0]["name"] == "hello"
    saved = manager.hooks.emit("model.after_save", model="User", instance="u1")
    assert saved[0]["action"] == "save"
    components = manager.hooks.emit("visual.components")
    assert components[0][0]["type"] == "pricing-table"
    assert manager.hooks.emit("studio.panels")[0][0]["id"] == "pricing"
