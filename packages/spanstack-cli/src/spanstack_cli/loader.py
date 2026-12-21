# Load an application from a "module:attribute" spec or a .py file path.
from __future__ import annotations

import importlib
import importlib.util
import sys
from pathlib import Path
from typing import Any


def load_app(spec: str) -> Any:
    """Examples: "app.main:app", "main:app", "examples/hello-world/main.py:app"."""
    if ":" not in spec:
        raise ValueError(f"App spec must look like 'module:attribute', got {spec!r}")
    module_part, _, attribute = spec.rpartition(":")
    if module_part.endswith(".py"):
        path = Path(module_part).resolve()
        if not path.exists():
            raise FileNotFoundError(f"No such file: {path}")
        sys.path.insert(0, str(path.parent))
        module_spec = importlib.util.spec_from_file_location(path.stem, path)
        if module_spec is None or module_spec.loader is None:
            raise ImportError(f"Cannot load {path}")
        module = importlib.util.module_from_spec(module_spec)
        sys.modules[path.stem] = module
        module_spec.loader.exec_module(module)
    else:
        if str(Path.cwd()) not in sys.path:
            sys.path.insert(0, str(Path.cwd()))
        module = importlib.import_module(module_part)
    app = getattr(module, attribute, None)
    if app is None:
        raise AttributeError(f"{module_part!r} has no attribute {attribute!r}")
    return app
