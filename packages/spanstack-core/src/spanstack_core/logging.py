# Logging setup: one structured-ish console format for the framework.
from __future__ import annotations

import logging
import sys

_configured = False


def configure_logging(level: str | int = "INFO", debug: bool = False) -> logging.Logger:
    global _configured
    resolved = logging.DEBUG if debug else level
    if isinstance(resolved, str):
        resolved = getattr(logging, resolved.upper(), logging.INFO)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%H:%M:%S")
    )
    root = logging.getLogger("spanstack")
    root.handlers = [handler]
    root.setLevel(resolved)
    root.propagate = False
    _configured = True
    return root


def get_logger(name: str = "spanstack") -> logging.Logger:
    if not _configured:
        configure_logging()
    return logging.getLogger(name if name.startswith("spanstack") else f"spanstack.{name}")
