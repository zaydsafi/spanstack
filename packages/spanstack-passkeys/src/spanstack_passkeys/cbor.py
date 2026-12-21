"""Minimal CBOR (RFC 8949) encoder/decoder for WebAuthn structures.

Supports unsigned/negative integers, byte strings, text strings, arrays,
maps (int/text keys), booleans, null and floats, including indefinite
lengths on decode. Tags and other simple values are rejected.
"""

from __future__ import annotations

import struct
from typing import Any

_MAX_DEPTH = 32


class CborError(ValueError):
    """Malformed or unsupported CBOR data."""


def _encode_head(major: int, value: int, out: bytearray) -> None:
    major <<= 5
    if value < 24:
        out.append(major | value)
    elif value < 256:
        out += bytes((major | 24, value))
    elif value < 65536:
        out.append(major | 25)
        out += struct.pack(">H", value)
    elif value < 4294967296:
        out.append(major | 26)
        out += struct.pack(">I", value)
    else:
        out.append(major | 27)
        out += struct.pack(">Q", value)


def _encode(value: Any, out: bytearray, depth: int) -> None:
    if depth > _MAX_DEPTH:
        raise CborError("CBOR nesting too deep")
    if value is True:
        out.append(0xF5)
    elif value is False:
        out.append(0xF4)
    elif value is None:
        out.append(0xF6)
    elif isinstance(value, int):
        if value >= 0:
            _encode_head(0, value, out)
        else:
            _encode_head(1, -1 - value, out)
    elif isinstance(value, (bytes, bytearray, memoryview)):
        data = bytes(value)
        _encode_head(2, len(data), out)
        out += data
    elif isinstance(value, str):
        data = value.encode("utf-8")
        _encode_head(3, len(data), out)
        out += data
    elif isinstance(value, (list, tuple)):
        _encode_head(4, len(value), out)
        for item in value:
            _encode(item, out, depth + 1)
    elif isinstance(value, dict):
        # Canonical-ish ordering: by encoded key bytes (length first).
        items = []
        for key, item in value.items():
            if not isinstance(key, (int, str)) or isinstance(key, bool):
                raise CborError(f"unsupported CBOR map key type: {type(key).__name__}")
            key_bytes = dumps(key)
            items.append((len(key_bytes), key_bytes, key, item))
        items.sort(key=lambda entry: (entry[0], entry[1]))
        _encode_head(5, len(items), out)
        for _, _, key, item in items:
            _encode(key, out, depth + 1)
            _encode(item, out, depth + 1)
    elif isinstance(value, float):
        out.append(0xFB)
        out += struct.pack(">d", value)
    else:
        raise CborError(f"unsupported type for CBOR encoding: {type(value).__name__}")


def dumps(value: Any) -> bytes:
    """Encode a Python value as CBOR bytes."""
    out = bytearray()
    _encode(value, out, 0)
    return bytes(out)


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def read(self, count: int) -> bytes:
        if self.pos + count > len(self.data):
            raise CborError("unexpected end of CBOR data")
        chunk = self.data[self.pos : self.pos + count]
        self.pos += count
        return chunk

    def argument(self, info: int) -> int | None:
        """Decode the argument; returns None for indefinite length (31)."""
        if info < 24:
            return info
        if info == 24:
            return self.read(1)[0]
        if info == 25:
            return struct.unpack(">H", self.read(2))[0]
        if info == 26:
            return struct.unpack(">I", self.read(4))[0]
        if info == 27:
            return struct.unpack(">Q", self.read(8))[0]
        if info == 31:
            return None
        raise CborError(f"reserved CBOR additional information: {info}")

    def decode(self, depth: int) -> Any:
        if depth > _MAX_DEPTH:
            raise CborError("CBOR nesting too deep")
        initial = self.read(1)[0]
        major, info = initial >> 5, initial & 0x1F
        if major == 6:
            raise CborError("CBOR tags are not supported")
        if major == 7:
            return self._simple(info)
        arg = self.argument(info)
        if major == 0:
            if arg is None:
                raise CborError("indefinite length not allowed for integers")
            return arg
        if major == 1:
            if arg is None:
                raise CborError("indefinite length not allowed for integers")
            return -1 - arg
        if major in (2, 3):
            return self._string(major, arg, depth)
        if major == 4:
            items = []
            if arg is None:
                while not self._break():
                    items.append(self.decode(depth + 1))
            else:
                for _ in range(arg):
                    items.append(self.decode(depth + 1))
            return items
        # major == 5, map
        result: dict[Any, Any] = {}
        pairs = arg
        while pairs is None or pairs > 0:
            if pairs is None and self._break():
                break
            key = self.decode(depth + 1)
            if not isinstance(key, (int, str)) or isinstance(key, bool):
                raise CborError(f"unsupported CBOR map key type: {type(key).__name__}")
            if key in result:
                raise CborError(f"duplicate CBOR map key: {key!r}")
            result[key] = self.decode(depth + 1)
            if pairs is not None:
                pairs -= 1
        return result

    def _break(self) -> bool:
        if self.pos < len(self.data) and self.data[self.pos] == 0xFF:
            self.pos += 1
            return True
        return False

    def _string(self, major: int, arg: int | None, depth: int) -> Any:
        if arg is not None:
            data = self.read(arg)
        else:
            chunks = []
            while not self._break():
                chunk = self.decode(depth + 1)
                if major == 2 and not isinstance(chunk, bytes):
                    raise CborError("indefinite byte string chunk is not bytes")
                if major == 3 and not isinstance(chunk, str):
                    raise CborError("indefinite text string chunk is not text")
                chunks.append(chunk)
            data = b"".join(chunks) if major == 2 else "".join(chunks).encode()
        if major == 2:
            return data
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise CborError("invalid UTF-8 in CBOR text string") from exc

    def _simple(self, info: int) -> Any:
        if info == 20:
            return False
        if info == 21:
            return True
        if info == 22:
            return None
        if info == 25:
            return struct.unpack(">e", self.read(2))[0]
        if info == 26:
            return struct.unpack(">f", self.read(4))[0]
        if info == 27:
            return struct.unpack(">d", self.read(8))[0]
        raise CborError(f"unsupported CBOR simple value: {info}")


def loads(data: bytes) -> Any:
    """Decode exactly one CBOR value; trailing bytes are an error."""
    value, consumed = loads_partial(data)
    if consumed != len(data):
        raise CborError("trailing bytes after CBOR value")
    return value


def loads_partial(data: bytes) -> tuple[Any, int]:
    """Decode one CBOR value, returning ``(value, bytes_consumed)``."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise CborError("CBOR input must be bytes")
    reader = _Reader(bytes(data))
    value = reader.decode(0)
    return value, reader.pos
