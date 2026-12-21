# Spanstack Tasks — routes entry point (MVC).
#
# The application factory and all request handling live in
# app/controllers/main.py; this module wires it up as ``app`` for the
# dev server / CLI:
#   uv run spanstack dev --app examples/spanstack-crud-app/routes.py:app
#   uv run python examples/spanstack-crud-app/run.py
from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

# The example package is named ``app`` (MVC convention); if another
# project's ``app`` package is already imported (e.g. in the full
# test suite), evict it so ``app.controllers`` resolves to this example.
_existing_app = sys.modules.get("app")
if _existing_app is not None:
    _paths = [Path(p) for p in getattr(_existing_app, "__path__", [])]
    if BASE_DIR / "app" not in _paths:
        for _name in [n for n in sys.modules if n == "app" or n.startswith("app.")]:
            del sys.modules[_name]

from app.controllers.main import create_app  # noqa: E402

__all__ = ["app", "create_app"]

app = create_app()
