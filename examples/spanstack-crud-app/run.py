#!/usr/bin/env python3
"""Run Spanstack Tasks with one command.

From the Spanstack repo root:
    uv run python examples/spanstack-crud-app/run.py
or with the framework CLI:
    uv run spanstack dev --app examples/spanstack-crud-app/backend/app.py:app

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

sys.path.insert(0, str(HERE / "backend"))


def main() -> None:
    from app import app  # backend/app.py
    from spanstack_cli.devserver import run_dev_server

    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    print(f"Spanstack Tasks running at http://{host}:{port}/  (Ctrl+C to stop)")
    run_dev_server(app, host, port)


if __name__ == "__main__":
    main()
