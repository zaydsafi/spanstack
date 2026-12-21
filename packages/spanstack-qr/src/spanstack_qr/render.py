"""Renderers for :class:`~spanstack_qr.core.QrCode`: SVG, terminal, PNG.

All renderers include a quiet zone (``border`` modules, default 4) unless
told otherwise. PNG output is a minimal 8-bit grayscale PNG written with
only ``zlib``/``struct`` from the standard library.
"""

from __future__ import annotations

import re
import struct
import zlib

from spanstack_qr.core import QrCode, QrError

_COLOUR_RE = re.compile(r"^(#[0-9a-fA-F]{3,8}|[a-zA-Z]{1,32}|none)$")


def _check_border(border: int) -> int:
    if not isinstance(border, int) or border < 0:
        raise QrError(f"border must be a non-negative int, got {border!r}")
    return border


def _check_colour(value: str, name: str) -> str:
    if not _COLOUR_RE.match(value):
        raise QrError(f"invalid {name} colour: {value!r}")
    return value


def to_svg(
    qr: QrCode,
    *,
    scale: int = 8,
    border: int = 4,
    dark: str = "#000000",
    light: str = "#ffffff",
) -> str:
    """Render as a standalone SVG string (one path of dark modules)."""
    _check_border(border)
    _check_colour(dark, "dark")
    _check_colour(light, "light")
    if not isinstance(scale, int) or scale < 1:
        raise QrError(f"scale must be a positive int, got {scale!r}")
    dim = qr.size + border * 2
    parts = []
    for y, row in enumerate(qr.modules):
        x = 0
        while x < qr.size:
            if row[x]:
                start = x
                while x < qr.size and row[x]:
                    x += 1
                width = x - start
                parts.append(f"M{start + border} {y + border}h{width}v1h-{width}z")
            else:
                x += 1
    path = "".join(parts)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{dim * scale}" '
        f'height="{dim * scale}" viewBox="0 0 {dim} {dim}">'
        f'<rect width="{dim}" height="{dim}" fill="{light}"/>'
        f'<path d="{path}" fill="{dark}"/></svg>'
    )


def to_terminal(qr: QrCode, *, border: int = 2, ansi: bool = False) -> str:
    """Render for a terminal.

    Default: Unicode half-block characters (two module rows per text row).
    With ``ansi=True``: two spaces per module with black/white background
    escape codes (one text row per module row).
    """
    _check_border(border)
    size = qr.size + border * 2

    def dark(x: int, y: int) -> bool:
        mx, my = x - border, y - border
        return 0 <= mx < qr.size and 0 <= my < qr.size and qr.modules[my][mx]

    lines: list[str] = []
    if ansi:
        for y in range(size):
            cells = ["\x1b[40m  " if dark(x, y) else "\x1b[47m  " for x in range(size)]
            lines.append("".join(cells) + "\x1b[0m")
        return "\n".join(lines)
    for y in range(0, size, 2):
        chars = []
        for x in range(size):
            top = dark(x, y)
            bottom = dark(x, y + 1) if y + 1 < size else False
            chars.append("█" if top and bottom else "▀" if top else "▄" if bottom else " ")
        lines.append("".join(chars).rstrip())
    return "\n".join(lines)


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + tag
        + data
        + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    )


def to_png_bytes(
    qr: QrCode,
    *,
    scale: int = 8,
    border: int = 4,
    dark: int = 0,
    light: int = 255,
) -> bytes:
    """Render as grayscale PNG bytes (8-bit, no interlace)."""
    _check_border(border)
    if not isinstance(scale, int) or scale < 1:
        raise QrError(f"scale must be a positive int, got {scale!r}")
    for name, value in (("dark", dark), ("light", light)):
        if not isinstance(value, int) or not 0 <= value <= 255:
            raise QrError(f"{name} gray value must be 0-255, got {value!r}")
    dim = (qr.size + border * 2) * scale
    raw = bytearray()
    for y in range(qr.size + border * 2):
        my = y - border
        row = bytearray()
        for x in range(qr.size + border * 2):
            mx = x - border
            is_dark = 0 <= mx < qr.size and 0 <= my < qr.size and qr.modules[my][mx]
            row.extend(bytes([dark if is_dark else light]) * scale)
        scanline = b"\x00" + bytes(row)  # filter type 0 (None)
        raw.extend(scanline * scale)
    ihdr = struct.pack(">IIBBBBB", dim, dim, 8, 0, 0, 0, 0)  # gray, 8-bit
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + _png_chunk(b"IEND", b"")
    )
