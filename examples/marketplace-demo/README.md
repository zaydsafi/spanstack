# Marketplace demo

End-to-end proof of the Milestone 12 plugin/registry/marketplace stack:

1. Publishes the real `examples/plugins/hello-world` sample plugin to a
   local registry directory (SHA-256 checksum + HMAC signature).
2. Searches the registry for `hello`.
3. Installs it into a demo project (`plugins/hello-world/` +
   `spanstack-lock.json`), verifying checksum and signature.
4. Enables it via `PluginManager` and fires the `app.startup` and
   `cli.commands` hooks, printing the greeting/command as proof.

## Run

From the repository root, after `uv sync`:

```bash
uv run python examples/marketplace-demo/demo.py
```

Without installing the workspace (source checkout only):

```bash
PYTHONPATH=packages/spanstack-plugins/src:packages/spanstack-registry/src \
    python examples/marketplace-demo/demo.py --workdir /tmp/spanstack-market
```

State goes to a temp directory unless `--workdir` is given. The signing
key in the demo is a placeholder — real registry keys stay secret. A
hosted public registry/marketplace is PLANNED; this demo uses the
local/private registry. See `docs/plugins-registry.md`.
