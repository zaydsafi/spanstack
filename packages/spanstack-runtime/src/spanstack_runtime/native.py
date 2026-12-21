# Native capability detection plus Python fallbacks with identical semantics.
#
# The Rust extension (module ``spanstack_native``, built with PyO3/maturin from
# native/crates/spanstack-native) is optional. Set SPANSTACK_DISABLE_NATIVE=1 to
# force the Python implementations, e.g. for benchmarking or debugging.
# Every public function below has a ``_fallback_*`` twin; parity between the
# two is covered by tests (tests/test_native_m10.py).
from __future__ import annotations

import base64 as _base64
import binascii
import csv as _csv
import html as _html
import io
import json
import math
import os
import re
import unicodedata
from typing import Any
from urllib.parse import quote as _quote
from urllib.parse import unquote as _unquote

_native: Any = None
if os.environ.get("SPANSTACK_DISABLE_NATIVE") != "1":
    try:
        import spanstack_native as _native_module

        _native = _native_module
    except ImportError:
        _native = None

_FUNCTIONS = [
    "checksum",
    "crc32",
    "slugify",
    "word_count",
    "sum_squares",
    "compress",
    "decompress",
    "compress_lz",
    "decompress_lz",
    "dumps_json",
    "loads_json",
    "escape_json_string",
    "parse_csv",
    "html_escape",
    "url_encode",
    "url_decode",
    "base64_encode",
    "base64_decode",
    "cosine_similarity",
    "vector_top_k",
    "groupby_aggregate",
]


def native_available() -> bool:
    return _native is not None


def native_version() -> str | None:
    return _native.version() if _native is not None else None


def capabilities() -> dict[str, Any]:
    """Report which runtime capabilities are active."""
    return {
        "native": native_available(),
        "native_version": native_version(),
        "backend": "rust" if native_available() else "python",
        "functions": list(_FUNCTIONS),
    }


def _has_native(name: str) -> bool:
    """True when the installed native module provides ``name``.

    Guards against a stale native build (older than this Python package):
    missing functions transparently use the fallback.
    """
    return _native is not None and hasattr(_native, name)


# -- Python fallbacks (must match the Rust implementations exactly) ----------


def _fallback_checksum(data: bytes) -> str:
    """FNV-1a 64-bit checksum as 16 hex characters."""
    value = 0xCBF29CE484222325
    for byte in data:
        value ^= byte
        value = (value * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return f"{value:016x}"


def _fallback_crc32(data: bytes) -> int:
    return binascii.crc32(data) & 0xFFFFFFFF


def _fallback_slugify(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text)
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text)
    return slug.strip("-")


def _fallback_word_count(text: str) -> int:
    return len(text.split())


def _fallback_sum_squares(values: list[float]) -> float:
    return sum(v * v for v in values)


def _fallback_compress(data: bytes) -> bytes:
    """Run-length encoding: (count:u8, byte) pairs, count in 1..=255."""
    out = bytearray()
    index = 0
    while index < len(data):
        byte = data[index]
        run = 1
        while index + run < len(data) and data[index + run] == byte and run < 255:
            run += 1
        out.append(run)
        out.append(byte)
        index += run
    return bytes(out)


def _fallback_decompress(data: bytes) -> bytes:
    if len(data) % 2 != 0:
        raise ValueError("Invalid RLE data: odd length")
    out = bytearray()
    for index in range(0, len(data), 2):
        out.extend([data[index + 1]] * data[index])
    return bytes(out)


def _flush_literals(out: bytearray, literals: bytes) -> None:
    rest = literals
    while rest:
        take = min(len(rest), 65535)
        out.append(0)
        out += take.to_bytes(2, "little")
        out += rest[:take]
        rest = rest[take:]


def _fallback_compress_lz(data: bytes) -> bytes:
    """Greedy LZ77, byte-identical to the Rust encoder (see compression crate)."""
    out = bytearray()
    table: dict[bytes, int] = {}
    literal_start = 0
    i = 0
    while i + 3 <= len(data):
        key = data[i : i + 3]
        pos = table.get(key)
        table[key] = i
        if pos is not None:
            offset = i - pos
            if 1 <= offset <= 65535:
                length = 3
                while (
                    length < 258
                    and i + length < len(data)
                    and data[pos + length] == data[i + length]
                ):
                    length += 1
                _flush_literals(out, data[literal_start:i])
                out.append(1)
                out += offset.to_bytes(2, "little")
                out += length.to_bytes(2, "little")
                anchor = i + length - 1
                if anchor + 3 <= len(data):
                    table[data[anchor : anchor + 3]] = anchor
                i += length
                literal_start = i
                continue
        i += 1
    _flush_literals(out, data[literal_start:])
    return bytes(out)


def _fallback_decompress_lz(data: bytes) -> bytes:
    out = bytearray()
    i = 0
    while i < len(data):
        tag = data[i]
        i += 1
        if tag == 0:
            if i + 2 > len(data):
                raise ValueError("invalid LZ data: truncated")
            length = int.from_bytes(data[i : i + 2], "little")
            i += 2
            if i + length > len(data):
                raise ValueError("invalid LZ data: truncated")
            out += data[i : i + length]
            i += length
        elif tag == 1:
            if i + 4 > len(data):
                raise ValueError("invalid LZ data: truncated")
            offset = int.from_bytes(data[i : i + 2], "little")
            length = int.from_bytes(data[i + 2 : i + 4], "little")
            i += 4
            if offset == 0 or offset > len(out):
                raise ValueError(f"invalid LZ data: bad offset {offset}")
            start = len(out) - offset
            for k in range(length):
                out.append(out[start + k])
        else:
            raise ValueError(f"invalid LZ data: bad tag {tag}")
    return bytes(out)


def _fallback_dumps_json(data: Any, ensure_ascii: bool = False, sort_keys: bool = True) -> str:
    return json.dumps(data, ensure_ascii=ensure_ascii, separators=(",", ":"), sort_keys=sort_keys)


def _fallback_escape_json_string(value: str, ensure_ascii: bool = False) -> str:
    # json.dumps of the string, minus the surrounding quotes, is the
    # definition the Rust escaper matches.
    return json.dumps(value, ensure_ascii=ensure_ascii)[1:-1]


def _fallback_parse_csv(text: str) -> list[list[str]]:
    return list(_csv.reader(io.StringIO(text, newline="")))


def _fallback_html_escape(text: str, quote: bool = True) -> str:
    return _html.escape(text, quote=quote)


def _fallback_url_encode(text: str, safe: str = "") -> str:
    return _quote(text, safe=safe)


def _fallback_url_decode(text: str) -> str:
    return _unquote(text)


def _fallback_base64_encode(data: bytes) -> str:
    return _base64.b64encode(data).decode("ascii")


def _fallback_base64_decode(text: str) -> bytes:
    try:
        return _base64.b64decode(text, validate=False)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(str(exc)) from exc


def _fallback_cosine_similarity(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        raise ValueError(f"cosine_similarity: dimension mismatch ({len(a)} != {len(b)})")
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm_a = sum(x * x for x in a)
    norm_b = sum(y * y for y in b)
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (math.sqrt(norm_a) * math.sqrt(norm_b))


def _fallback_vector_top_k(
    query: list[float], vectors: list[list[float]], k: int
) -> list[tuple[int, float]]:
    scored = [
        (index, _fallback_cosine_similarity(query, vector)) for index, vector in enumerate(vectors)
    ]
    scored.sort(key=lambda item: (-item[1], item[0]))
    return scored[:k]


def _fallback_groupby_aggregate(
    keys: list[str], values: list[float], op: str = "sum"
) -> dict[str, float]:
    if len(keys) != len(values):
        raise ValueError(
            f"groupby_aggregate: keys/values length mismatch ({len(keys)} != {len(values)})"
        )
    if op not in ("sum", "count", "mean", "min", "max"):
        raise ValueError(f"groupby_aggregate: unknown op {op!r}")
    groups: dict[str, list[float]] = {}
    for key, value in zip(keys, values, strict=True):
        groups.setdefault(key, []).append(float(value))
    result: dict[str, float] = {}
    for key, items in groups.items():
        if op == "sum":
            result[key] = sum(items)
        elif op == "count":
            result[key] = float(len(items))
        elif op == "mean":
            result[key] = sum(items) / len(items)
        elif op == "min":
            result[key] = min(items)
        else:
            result[key] = max(items)
    return result


# -- Public API: native when available, fallback otherwise -------------------


def checksum(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    if _has_native("checksum"):
        return str(_native.checksum(raw))
    return _fallback_checksum(raw)


def crc32(data: bytes | str) -> int:
    """CRC-32 (IEEE) as an unsigned 32-bit integer."""
    raw = data.encode("utf-8") if isinstance(data, str) else data
    if _has_native("crc32"):
        return int(_native.crc32(raw))
    return _fallback_crc32(raw)


def slugify(text: str) -> str:
    if _has_native("slugify"):
        return str(_native.slugify(text))
    return _fallback_slugify(text)


def word_count(text: str) -> int:
    if _has_native("word_count"):
        return int(_native.word_count(text))
    return _fallback_word_count(text)


def sum_squares(values: list[float]) -> float:
    if _has_native("sum_squares"):
        return float(_native.sum_squares([float(v) for v in values]))
    return _fallback_sum_squares(values)


def compress(data: bytes) -> bytes:
    if _has_native("compress"):
        return bytes(_native.compress(data))
    return _fallback_compress(data)


def decompress(data: bytes) -> bytes:
    if _has_native("decompress"):
        return bytes(_native.decompress(data))
    return _fallback_decompress(data)


def compress_lz(data: bytes) -> bytes:
    """LZ77 compression (better ratio than RLE on text; see crate docs)."""
    if _has_native("compress_lz"):
        return bytes(_native.compress_lz(data))
    return _fallback_compress_lz(data)


def decompress_lz(data: bytes) -> bytes:
    if _has_native("decompress_lz"):
        return bytes(_native.decompress_lz(data))
    return _fallback_decompress_lz(data)


def dumps_json(data: Any, *, ensure_ascii: bool = False, sort_keys: bool = True) -> str:
    """Compact JSON, byte-identical to ``json.dumps`` with compact separators.

    Native path supports dict (str keys) / list / tuple / str / int (i64) /
    float / bool / None. Anything else (int keys, big ints, custom objects)
    transparently falls back to the stdlib encoder, so semantics never
    change — only speed does.
    """
    if _has_native("dumps_json"):
        try:
            return str(_native.dumps_json(data, ensure_ascii, sort_keys))
        except (TypeError, ValueError, OverflowError):
            pass
    return _fallback_dumps_json(data, ensure_ascii, sort_keys)


def loads_json(text: str) -> Any:
    return json.loads(text)


def escape_json_string(value: str, *, ensure_ascii: bool = False) -> str:
    """Escape ``value`` for inclusion inside JSON double quotes."""
    if _has_native("escape_json_string"):
        try:
            return str(_native.escape_json_string(value, ensure_ascii))
        except TypeError:  # stale native build without ensure_ascii arg
            if not ensure_ascii:
                return str(_native.escape_json_string(value))
    return _fallback_escape_json_string(value, ensure_ascii)


def parse_csv(text: str) -> list[list[str]]:
    """Parse CSV (default excel dialect) into rows of strings."""
    if _has_native("parse_csv"):
        return [list(row) for row in _native.parse_csv(text)]
    return _fallback_parse_csv(text)


def html_escape(text: str, *, quote: bool = True) -> str:
    if _has_native("html_escape"):
        return str(_native.html_escape(text, quote))
    return _fallback_html_escape(text, quote)


def url_encode(text: str, *, safe: str = "") -> str:
    """Percent-encode like ``urllib.parse.quote(text, safe=safe)``."""
    if _has_native("url_encode"):
        return str(_native.url_encode(text, safe))
    return _fallback_url_encode(text, safe)


def url_decode(text: str) -> str:
    """Percent-decode like ``urllib.parse.unquote`` (``+`` stays literal)."""
    if _has_native("url_decode"):
        return str(_native.url_decode(text))
    return _fallback_url_decode(text)


def base64_encode(data: bytes) -> str:
    if _has_native("base64_encode"):
        return str(_native.base64_encode(data))
    return _fallback_base64_encode(data)


def base64_decode(text: str | bytes) -> bytes:
    raw = text.decode("ascii", errors="ignore") if isinstance(text, bytes) else text
    if _has_native("base64_decode"):
        return bytes(_native.base64_decode(raw))
    return _fallback_base64_decode(raw)


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if _has_native("cosine_similarity"):
        return float(_native.cosine_similarity([float(v) for v in a], [float(v) for v in b]))
    return _fallback_cosine_similarity([float(v) for v in a], [float(v) for v in b])


def vector_top_k(
    query: list[float], vectors: list[list[float]], k: int = 10
) -> list[tuple[int, float]]:
    """Indices+scores of the ``k`` vectors most cosine-similar to ``query``."""
    if k < 0:
        raise ValueError("vector_top_k: k must be >= 0")
    if _has_native("vector_top_k"):
        rows = _native.vector_top_k(
            [float(v) for v in query], [[float(v) for v in vec] for vec in vectors], k
        )
        return [(int(index), float(score)) for index, score in rows]
    return _fallback_vector_top_k(
        [float(v) for v in query], [[float(v) for v in vec] for vec in vectors], k
    )


def groupby_aggregate(keys: list[str], values: list[float], op: str = "sum") -> dict[str, float]:
    """Aggregate ``values`` grouped by ``keys`` (first-seen key order).

    ``op`` is one of sum/count/mean/min/max. Counts are returned as floats
    for a uniform numeric type across backends.
    """
    if _has_native("groupby_aggregate"):
        rows = _native.groupby_aggregate([str(key) for key in keys], [float(v) for v in values], op)
        return {str(key): float(value) for key, value in rows}
    return _fallback_groupby_aggregate([str(key) for key in keys], values, op)
