# Plugins, Registry & Marketplace (Milestone 12)

Status, honestly: the plugin system, the local/private registry and the
Studio Marketplace view are **implemented and tested** in this
repository. A **hosted public registry/marketplace is PLANNED** — there
is no public server, no accounts, and no public-key signing yet.
Everything below runs locally or against a registry you host yourself.

Packages: `spanstack-plugins` and `spanstack-registry` (both stdlib-only,
standalone). Sample plugins: `examples/plugins/` (`hello-world`,
`audit-logger`, `custom-visual-component`). Runnable end-to-end demo:
`examples/marketplace-demo/`.

## Writing a plugin

Scaffold one (CLI wiring lands with the Milestone 12 integration;
the generator is `spanstack_plugins.make_plugin(path, name)`):

```bash
spanstack make:plugin my-plugin
```

A plugin is a directory with a manifest and a Python entrypoint:

```json
{
  "name": "my-plugin",
  "version": "1.0.0",
  "author": "Hasas Tech",
  "description": "What it does",
  "permissions": ["filesystem"],
  "compatibility": {"spanstack": ">=0.11.0,<1.0.0", "python": ">=3.11"},
  "hooks": ["app.startup", "cli.commands"],
  "dependencies": {"audit-logger": "^1.0.0"},
  "entrypoint": "plugin:register",
  "category": "utilities",
  "keywords": ["example"],
  "settings": {"greeting": "Hello"}
}
```

`plugin.toml` (optionally wrapped in a `[plugin]` table) works too.
The manifest is validated as a whole — every problem is reported at
once. Names are slugs, versions are semver, permissions and hooks must
be known values, dependency ranges must parse.

```python
def register(ctx):
    def on_startup(app=None):
        return f"{ctx.settings['greeting']} from {ctx.name}"

    ctx.on("app.startup", on_startup, priority=10)
```

The entrypoint may also be an object with `register(ctx)` and optional
`teardown(ctx)`.

### Hooks

| Hook | Fired when |
| --- | --- |
| `app.startup` / `app.shutdown` | host lifecycle |
| `request.before` / `request.after` | around HTTP handling |
| `model.before_save` / `model.after_save` | ORM writes (needs `database`) |
| `model.before_delete` / `model.after_delete` | ORM deletes (needs `database`) |
| `cli.commands` | contribute CLI commands (return command dicts) |
| `studio.panels` | contribute Studio panels |
| `visual.components` | contribute visual-builder components |
| `ai.tools` | contribute AI tools |
| `admin.widgets` | contribute admin widgets (needs `admin`) |

Handlers run in priority order (lower number first, registration order
breaks ties). **Error isolation:** a handler that raises is logged and
recorded in `HookRegistry.errors`; the remaining handlers still run and
the host never sees the exception.

### Permissions (security model)

Capabilities: `network`, `filesystem`, `database`, `admin`
(aliases `net`/`fs`/`db` are normalized). Enforcement happens **at
registration**:

- A plugin may only register hooks declared in its manifest.
- A capability must be **declared** in the manifest *and* **granted**
  by the host (`PluginManager(granted_permissions={...})`). Requesting
  an undeclared or ungranted capability raises `PermissionDenied`.
- Model-event hooks require `database`; `admin.widgets` requires
  `admin`. Other hooks can demand a capability explicitly:
  `ctx.on(hook, handler, capability="network")`.
- `ctx.has("admin")` lets a plugin degrade gracefully instead of
  failing (see the `audit-logger` sample).
- `granted_permissions=None` (the default) grants everything declared —
  convenient for development. **A production host should pass an
  explicit grant set.**

Plugins run **in-process with the host's privileges** — permissions are
a declaration/enforcement contract for honest plugins and a review
signal, not a sandbox. Only install plugins you trust; review declared
permissions before granting them. Sandboxing untrusted plugins is
PLANNED, not implemented.

### Lifecycle

`PluginManager(project_dir)` owns `<project>/plugins/<name>/` and the
atomic state file `<project>/.spanstack/plugins-state.json` (enabled
flags, granted permissions, per-plugin settings).

- `install(source_dir_or_zip, enable=False)` — staged, validated,
  compatibility-checked; any failure rolls back files and state.
  Zip extraction rejects path traversal.
- `enable(name)` / `disable(name)` — load the entrypoint and register
  hooks; a plugin that fails to register leaves no hooks behind.
  `enable_all()` restores enabled plugins at host startup.
- `upgrade(source)` — keeps the previous copy until the new one is in
  place and re-enabled; failure restores the working version.
- `uninstall(name)`, `list_installed()`, `settings(name)` /
  `set_setting(name, key, value)` (persisted; `ctx.set_setting` too).
- Discovery: `discover_local(dir)` scans for plugin folders;
  `discover_entry_points()` reads the `spanstack.plugins` entry-point
  group via `importlib.metadata`. Broken entries are reported in the
  result, never fatal.

## Registry

`RegistryStore(root)` is a file-backed registry (`index.json` +
`artifacts/<name>/<version>.zip`, atomic index writes).

- **Publish** metadata + artifact bytes. Versions are **immutable**:
  republishing the same name+version is rejected (409), even with
  identical bytes.
- **Yank** hides a version from search/resolution and refuses
  downloads (410), while keeping it in the index for lockfile
  forensics. `allow_yanked=True` is the explicit escape hatch.
- **Search** by text/category, **download** with stats,
  **categories**, **ratings/reviews** (one review per user, replaced
  on re-rate), **featured** (flagged first), **trending** (downloads
  in the last 7 days), **detail** with sanitized README HTML (escaped
  first, then a small markdown subset — raw HTML never passes),
  **updates-available** checks, **stats**.

### Integrity: checksum + signature

Every artifact carries a SHA-256 checksum. With a signing key it also
carries an **HMAC-SHA256** signature over `name@version\n<sha256>`
(`spanstack_registry.signing`). Installs always verify the checksum and,
when a key is configured, the signature; tampered artifacts are
refused before extraction.

Honest limitation: HMAC is a **shared secret** — anyone who can verify
can also sign. It proves "came from a key holder, unaltered", which is
right for private registries. A hosted public registry needs
asymmetric (public-key) signatures; that is PLANNED.

### Server (private registry)

`create_registry_app(store, api_keys=..., signing_key=...)` is a
standalone ASGI app; `serve_registry(store, host, port)` runs it on a
stdlib HTTP server:

```
POST /registry/packages                        publish (API key)
POST /registry/packages/{name}/{version}/yank  yank (API key)
GET  /registry/search?q=&category=
GET  /registry/packages/{name}                 detail + readme_html
GET  /registry/packages/{name}/versions
GET  /registry/packages/{name}/{version}
GET  /registry/packages/{name}/{version}/download
GET  /registry/categories | /featured | /trending | /stats
POST /registry/packages/{name}/reviews
```

Publish/yank require an API key (`X-API-Key` or `Authorization:
Bearer`) **when keys are configured** — via `store.create_api_key(name)`
(only the SHA-256 hash is stored; the key is shown once), explicit
`api_keys=`, or an `auth_checker(key)` hook for enterprise identity.
With no keys the registry is open: local development only.

### Client

`RegistryClient(registry)` takes an `http(s)://` URL or a local
directory (`file://` also works) — the local transport is how
offline/private registries and tests run without a server.

- `publish(plugin_dir_or_zip)` — zips the directory reproducibly,
  attaches README + checksum (+ signature with a key).
- `search()`, `detail()`, `versions()`, `download()`, `stats()`, `yank()`.
- `install(name, project, version_range=None, enable=False)` —
  resolves dependencies transitively (semver ranges `>= < == != ^ ~`,
  wildcards; highest satisfying version), reports conflicts with the
  constraints that caused them, verifies checksum/signature, extracts
  safely into `<project>/plugins/`, and writes
  `<project>/spanstack-lock.json` (version, requested range, checksum,
  signature, dependencies, registry). Failed installs roll back.
  `enable=True` additionally enables via `spanstack-plugins`.
- `list_installed(project)`, `updates(project)`, `update(project, name?)`,
  `remove(name, project)` (refuses while other packages depend on it).

CLI-shaped helpers for the `spanstack package ...` commands live in
`spanstack_registry.client` (`package_publish/search/install/list/update/
remove`) and `spanstack_plugins.manager` (`plugin_list/enable/disable`,
`make_plugin`).

## Studio Marketplace

Studio gains a **Market** view (`/api/marketplace/*`, studio-token
auth like every Studio API): browse/search with category + sort,
package detail (sanitized README, versions, reviews), install
(workspace-confined: `<workspace>/plugins` + `spanstack-lock.json`),
installed list and updates. The registry defaults to the local
`<workspace>/.spanstack/registry`; point Studio at another directory or a
registry URL with `create_studio_app(..., marketplace_registry=...)`.
Without `spanstack-registry` installed the routes answer 501 and Studio
still starts. There is no seed/fake catalog: an empty registry shows
an empty marketplace until you publish something.

## What is NOT here (PLANNED)

- Hosted public registry/marketplace, publisher accounts, namespaces.
- Public-key (asymmetric) package signing and key revocation.
- Plugin sandboxing / process isolation for untrusted code.
- Payments, paid plugins, publisher verification badges.
