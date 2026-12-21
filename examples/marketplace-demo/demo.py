"""Marketplace demo (Milestone 12): publish -> search -> install -> enable.

Run from the repository root (after ``uv sync``)::

    uv run python examples/marketplace-demo/demo.py
    # or, without installing the workspace:
    PYTHONPATH=packages/spanstack-plugins/src:packages/spanstack-registry/src \\
        python examples/marketplace-demo/demo.py

It publishes the real ``examples/plugins/hello-world`` sample to a local
registry directory, searches it, installs it into a demo project with
checksum + HMAC signature verification, enables it through the plugin
manager and fires ``app.startup`` — printing proof at each step.  All
state lives in a temp directory unless ``--workdir`` is given.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

# Allow running straight from a source checkout without installing.
_REPO = Path(__file__).resolve().parents[2]
for _package in ("spanstack-plugins", "spanstack-registry"):
    _src = _REPO / "packages" / _package / "src"
    if _src.is_dir() and str(_src) not in sys.path:
        sys.path.insert(0, str(_src))

from spanstack_plugins import PluginManager  # noqa: E402
from spanstack_registry import RegistryClient  # noqa: E402

SAMPLE = _REPO / "examples" / "plugins" / "hello-world"
SIGNING_KEY = "demo-signing-key"  # demo only; real keys stay secret


def run_demo(workdir: Path | str | None = None) -> dict:
    """Run the full flow; returns a proof dict (also printed)."""
    root = Path(workdir) if workdir else Path(tempfile.mkdtemp(prefix="spanstack-market-"))
    registry_dir = root / "registry"
    project_dir = root / "project"
    project_dir.mkdir(parents=True, exist_ok=True)

    client = RegistryClient(registry_dir, signing_key=SIGNING_KEY)
    record = client.publish(SAMPLE)
    print(
        f"published {record['name']} {record['version']} "
        f"sha256={record['checksum'][:16]}… signature={record['signature'][:24]}…"
    )

    results = client.search("hello")
    print(f"search 'hello' -> {[p['name'] for p in results]}")
    assert [p["name"] for p in results] == ["hello-world"]

    installed = client.install("hello-world", project_dir, enable=True)
    print(f"installed {installed['installed']} lockfile={installed['lockfile']}")

    manager = PluginManager(project_dir)
    manager.enable_all()
    greetings = manager.hooks.emit("app.startup")
    commands = manager.hooks.emit("cli.commands")
    print(f"app.startup hook -> {greetings}")
    print(f"cli.commands hook -> {commands}")
    assert greetings == ["Hello from hello-world"]
    assert commands[0][0]["name"] == "hello"
    print("marketplace demo OK")
    return {
        "published": f"{record['name']}@{record['version']}",
        "search": [p["name"] for p in results],
        "installed": installed["installed"],
        "greetings": greetings,
        "workdir": str(root),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--workdir", default=None, help="keep registry/project here instead of a temp dir"
    )
    args = parser.parse_args()
    run_demo(args.workdir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
