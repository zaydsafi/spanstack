"""Geohash encode/decode/neighbors (standard base32 geohash).

Precision guide (cell size, approx.): 1 ≈ 5000 km, 4 ≈ 39×20 km,
5 ≈ 4.9×4.9 km, 6 ≈ 1.2×0.6 km, 7 ≈ 150 m, 9 ≈ 5 m, 12 ≈ 4 cm.
"""

from __future__ import annotations

from .core import BoundingBox, Point, PointLike, as_point
from .errors import InvalidCoordinateError, InvalidGeohashError

_ALPHABET = "0123456789bcdefghjkmnpqrstuvwxyz"
_VALUES = {ch: i for i, ch in enumerate(_ALPHABET)}
MAX_PRECISION = 12


def geohash_encode(point: PointLike, precision: int = MAX_PRECISION) -> str:
    """Encode ``point`` (or use ``geohash_encode((lat, lon), precision)``)."""
    if isinstance(precision, bool) or not isinstance(precision, int):
        raise InvalidCoordinateError(f"precision must be an int, got {precision!r}")
    if not 1 <= precision <= MAX_PRECISION:
        raise InvalidCoordinateError(f"precision must be 1..{MAX_PRECISION}, got {precision}")
    p = as_point(point)
    lat_range, lon_range = [-90.0, 90.0], [-180.0, 180.0]
    chars: list[str] = []
    bits = 0
    value = 0
    even = True  # first bit is longitude
    while len(chars) < precision:
        if even:
            mid = sum(lon_range) / 2
            if p.lon >= mid:
                value = value * 2 + 1
                lon_range[0] = mid
            else:
                value *= 2
                lon_range[1] = mid
        else:
            mid = sum(lat_range) / 2
            if p.lat >= mid:
                value = value * 2 + 1
                lat_range[0] = mid
            else:
                value *= 2
                lat_range[1] = mid
        even = not even
        bits += 1
        if bits == 5:
            chars.append(_ALPHABET[value])
            bits = 0
            value = 0
    return "".join(chars)


def _validate(geohash: str) -> str:
    if not isinstance(geohash, str) or not geohash:
        raise InvalidGeohashError(f"geohash must be a non-empty string, got {geohash!r}")
    lowered = geohash.lower()
    if len(lowered) > MAX_PRECISION or any(ch not in _VALUES for ch in lowered):
        raise InvalidGeohashError(f"invalid geohash: {geohash!r}")
    return lowered


def geohash_bbox(geohash: str) -> BoundingBox:
    """The exact cell a geohash denotes."""
    hashed = _validate(geohash)
    lat_range, lon_range = [-90.0, 90.0], [-180.0, 180.0]
    even = True
    for ch in hashed:
        bits = _VALUES[ch]
        for shift in (4, 3, 2, 1, 0):
            bit = (bits >> shift) & 1
            span = lon_range if even else lat_range
            mid = sum(span) / 2
            if bit:
                span[0] = mid
            else:
                span[1] = mid
            even = not even
    return BoundingBox(lat_range[0], lat_range[1], lon_range[0], lon_range[1])


def geohash_decode(geohash: str) -> Point:
    """Center point of the geohash cell."""
    return geohash_bbox(geohash).center


def geohash_neighbors(geohash: str) -> dict[str, str]:
    """The 8 adjacent cells at the same precision, keyed by direction.

    Keys: ``n``, ``ne``, ``e``, ``se``, ``s``, ``sw``, ``w``, ``nw``.
    Longitude wraps at the antimeridian; stepping over a pole reflects
    latitude and flips longitude by 180° (the cell on the other side).
    """
    hashed = _validate(geohash)
    box = geohash_bbox(hashed)
    center = box.center
    d_lat = box.max_lat - box.min_lat
    d_lon = box.max_lon - box.min_lon
    offsets = {
        "n": (1, 0),
        "ne": (1, 1),
        "e": (0, 1),
        "se": (-1, 1),
        "s": (-1, 0),
        "sw": (-1, -1),
        "w": (0, -1),
        "nw": (1, -1),
    }
    neighbors: dict[str, str] = {}
    for name, (lat_steps, lon_steps) in offsets.items():
        lat = center.lat + lat_steps * d_lat
        lon = center.lon + lon_steps * d_lon
        if lat > 90.0:
            lat, lon = 180.0 - lat, lon + 180.0
        elif lat < -90.0:
            lat, lon = -180.0 - lat, lon + 180.0
        lon = (lon + 180.0) % 360.0 - 180.0
        neighbors[name] = geohash_encode(Point(lat, lon), len(hashed))
    return neighbors
