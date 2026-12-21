"""Grouping: normalize volatile message/path parts, then hash to a fingerprint.

Two events group together when exception type, normalized message, and the
normalized stack (basename + function per frame, line numbers dropped) match.
That makes ``user 42 not found`` / ``user 99 not found`` one issue, and a code
edit that only shifts line numbers does not split an issue.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import PurePosixPath, PureWindowsPath

from .models import Frame

_UUID = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_HEX = re.compile(r"\b0x[0-9a-fA-F]+\b|\b[0-9a-fA-F]{32,}\b")
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b")
_IP = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b")
_PATH = re.compile(r"(?:[A-Za-z]:)?(?:/[\w.@+-]+){2,}")
_QUOTED = re.compile(r"'[^']{0,80}'|\"[^\"]{0,80}\"")
_NUMBER = re.compile(r"\b\d+(?:\.\d+)?\b")
_WS = re.compile(r"\s+")


def normalize_message(message: str) -> str:
    """Replace ids, numbers, paths, emails, IPs and quoted values with markers."""
    text = _UUID.sub("<uuid>", message)
    text = _EMAIL.sub("<email>", text)
    text = _IP.sub("<ip>", text)
    text = _HEX.sub("<hex>", text)
    text = _PATH.sub(lambda m: "<path>/" + m.group(0).rstrip("/").rsplit("/", 1)[-1], text)
    text = _QUOTED.sub("<str>", text)
    text = _NUMBER.sub("<num>", text)
    return _WS.sub(" ", text).strip()


def normalize_path(filename: str) -> str:
    """Basename only, so deploy prefixes (/srv/app, C:\\app) do not split groups."""
    name = filename.replace("\\", "/").rstrip("/")
    if not name:
        return "<unknown>"
    base = PurePosixPath(name).name or PureWindowsPath(filename).name
    return base or "<unknown>"


def fingerprint_for(
    exception_type: str,
    message: str,
    frames: list[Frame] | None = None,
    *,
    custom: str | None = None,
) -> str:
    """Stable 32-hex-char grouping key. ``custom`` overrides grouping entirely."""
    if custom:
        return hashlib.sha256(("custom\x00" + custom).encode()).hexdigest()[:32]
    parts = [exception_type, normalize_message(message)]
    for frame in frames or []:
        parts.append(f"{normalize_path(frame.filename)}:{frame.function}")
    return hashlib.sha256("\x00".join(parts).encode()).hexdigest()[:32]
