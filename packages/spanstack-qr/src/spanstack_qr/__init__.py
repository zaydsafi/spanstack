"""Spanstack QR: pure-Python QR Code encoder (byte mode, versions 1-10)."""

from spanstack_qr.core import (
    MAX_VERSION,
    MIN_VERSION,
    QrCapacityError,
    QrCode,
    QrError,
    byte_capacity,
    data_codewords,
    encode,
    format_bits,
    reed_solomon_divisor,
    reed_solomon_remainder,
    total_codewords,
    version_bits,
)
from spanstack_qr.render import to_png_bytes, to_svg, to_terminal

__version__ = "0.21.0-alpha"

__all__ = [
    "MAX_VERSION",
    "MIN_VERSION",
    "QrCapacityError",
    "QrCode",
    "QrError",
    "byte_capacity",
    "data_codewords",
    "encode",
    "format_bits",
    "reed_solomon_divisor",
    "reed_solomon_remainder",
    "to_png_bytes",
    "to_svg",
    "to_terminal",
    "total_codewords",
    "version_bits",
]
