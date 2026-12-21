# Snapshot assertions: JSON/text golden files with an update env var.
#
# A missing snapshot FAILS (it is never silently created in CI); set
# SPANSTACK_UPDATE_SNAPSHOTS=1 (or pass update=True) to write/refresh.
from __future__ import annotations

import difflib
import json
import os
import re
from pathlib import Path
from typing import Any

__all__ = ["UPDATE_ENV_VAR", "assert_snapshot", "snapshot_path"]

UPDATE_ENV_VAR = "SPANSTACK_UPDATE_SNAPSHOTS"
_DIR_ENV_VAR = "SPANSTACK_SNAPSHOT_DIR"
_TRUTHY = {"1", "true", "yes", "on"}


def _serialize(value: Any) -> tuple[str, str]:
    """(text, suffix) — JSON for structured data, plain text for str/bytes."""
    if isinstance(value, str):
        return value if value.endswith("\n") else value + "\n", ".snap.txt"
    if isinstance(value, (bytes, bytearray)):
        text = bytes(value).decode("utf-8")
        return text if text.endswith("\n") else text + "\n", ".snap.txt"
    return json.dumps(value, indent=2, sort_keys=True, default=str) + "\n", ".snap.json"


def snapshot_path(name: str, value: Any, snapshot_dir: str | Path | None = None) -> Path:
    _text, suffix = _serialize(value)
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("._") or "snapshot"
    directory = Path(snapshot_dir or os.environ.get(_DIR_ENV_VAR) or Path.cwd() / "__snapshots__")
    return directory / f"{safe}{suffix}"


def assert_snapshot(
    value: Any,
    name: str,
    *,
    snapshot_dir: str | Path | None = None,
    update: bool | None = None,
) -> Path:
    """Assert ``value`` matches the stored snapshot ``name``.

    Dicts/lists/numbers serialize as sorted, indented JSON; strings and
    bytes as text.  ``update=None`` reads SPANSTACK_UPDATE_SNAPSHOTS.
    Returns the snapshot path.
    """
    text, _suffix = _serialize(value)
    path = snapshot_path(name, value, snapshot_dir)
    should_update = (
        os.environ.get(UPDATE_ENV_VAR, "").strip().lower() in _TRUTHY if update is None else update
    )
    if should_update:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path
    if not path.exists():
        raise AssertionError(
            f"snapshot {name!r} does not exist at {path}; run with {UPDATE_ENV_VAR}=1 to create it"
        )
    expected = path.read_text(encoding="utf-8")
    if expected != text:
        diff = "\n".join(
            difflib.unified_diff(
                expected.splitlines(),
                text.splitlines(),
                fromfile=f"snapshot:{name}",
                tofile="actual",
                lineterm="",
            )
        )
        raise AssertionError(
            f"snapshot {name!r} mismatch ({path}); run with {UPDATE_ENV_VAR}=1 to update\n{diff}"
        )
    return path
