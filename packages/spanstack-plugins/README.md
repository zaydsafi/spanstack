# spanstack-plugins

Spanstack plugin system (Milestone 12). Stdlib-only, standalone.

- **Manifest** (`plugin.json` / `plugin.toml`): name, version (semver),
  author, permissions (`network`/`filesystem`/`database`/`admin`),
  compatibility ranges, declared hooks, dependencies, entrypoint,
  category/keywords, settings defaults. Parsed and validated with all
  problems reported at once.
- **Discovery**: local directory scan + `spanstack.plugins` entry points
  (`importlib.metadata`); broken entries are reported, never fatal.
- **Lifecycle** (`PluginManager`): install (dir or .zip, staged +
  validated), enable/disable, uninstall, upgrade with rollback to the
  previous working copy; state in `.spanstack/plugins-state.json` written
  atomically; per-plugin settings persisted there.
- **Hooks**: `app.startup/shutdown`, `request.before/after`,
  `model.before/after_save/delete`, `cli.commands`, `studio.panels`,
  `visual.components`, `ai.tools`, `admin.widgets`. Priority order
  (lower first); a raising handler is logged and isolated.
- **Permissions**: enforced at registration — a plugin may only register
  declared hooks, and capabilities must be declared in the manifest
  *and* granted by the host (`PluginManager(granted_permissions=...)`;
  `None` grants everything declared, for development).
- **Generator**: `make_plugin(path, name)` scaffolds a plugin
  (behind `spanstack make:plugin`).

Sample plugins live in `examples/plugins/` (hello-world, audit-logger,
custom-visual-component). Full guide: `docs/plugins-registry.md`.
