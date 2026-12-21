#!/usr/bin/env python3
"""Spanstack Tasks — run with one command.

From the Spanstack repo root:
    uv run python examples/spanstack-crud-app/run.py
or with the framework CLI:
    uv run spanstack dev --app examples/spanstack-crud-app/routes.py:app

From the standalone zip (framework vendored under vendor/):
    python3 run.py

Then open http://127.0.0.1:8000/  (PORT/HOST env vars override).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

# Standalone zip layout: vendored framework packages live in vendor/.
_vendor = HERE / "vendor"
if _vendor.is_dir():
    for entry in sorted(_vendor.iterdir()):
        if entry.is_dir():
            sys.path.insert(0, str(entry))

# Example root on sys.path so ``routes`` and the ``app`` MVC package
# (app/models, app/controllers, app/views) import from here.
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))


def main() -> None:
    # Evict another example's ``routes``/``app`` if this process already
    # imported one (both examples use the same MVC module names).
    for name in ("routes", "app"):
        module = sys.modules.get(name)
        if module is not None:
            module_file = getattr(module, "__file__", None)
            if module_file is None or HERE not in Path(module_file).resolve().parents:
                for stale in [n for n in sys.modules if n == name or n.startswith(name + ".")]:
                    del sys.modules[stale]

    from routes import app  # routes.py -> app.controllers.main.create_app()
    from spanstack_cli.devserver import run_dev_server

    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    print(f"Spanstack Tasks running at http://{host}:{port}/  (Ctrl+C to stop)")
    run_dev_server(app, host, port)


if __name__ == "__main__":
    main()
