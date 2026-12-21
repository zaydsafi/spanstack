"""Coordinates and spherical geometry.

Conventions: :class:`Point` is ``(lat, lon)`` in decimal degrees — the
opposite order from GeoJSON positions ``[lon, lat]``. Functions accept a
``Point`` or a plain ``(lat, lon)`` tuple. Distances use a spherical Earth
(mean radius 6371.0088 km); expect up to ~0.5% error versus geodesic
(WGS-84 ellipsoid) distances. That is fine for radius search, geofencing
and display, and not a substitute for surveying-grade geodesy.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

from .errors import InvalidCoordinateError

EARTH_RADIUS_KM = 6371.0088
Unit = Literal["km", "m", "mi"]
_UNIT_FACTORS: dict[str, float] = {"km": 1.0, "m": 1000.0, "mi": 0.621371192237334}


@dataclass(frozen=True)
class Point:
    """A validated latitude/longitude pair (decimal degrees)."""

    lat: float
    lon: float

    def __post_init__(self) -> None:
        for name, value, limit in (("lat", self.lat, 90.0), ("lon", self.lon, 180.0)):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise InvalidCoordinateError(f"{name} must be a number, got {value!r}")
            if not math.isfinite(value) or not -limit <= value <= limit:
                raise InvalidCoordinateError(f"{name} {value} out of range ±{limit}")
        object.__setattr__(self, "lat", float(self.lat))
        object.__setattr__(self, "lon", float(self.lon))

    def __iter__(self):  # type: ignore[no-untyped-def]
        yield self.lat
        yield self.lon

    def to_geojson_position(self) -> list[float]:
        """GeoJSON order: ``[lon, lat]``."""
        return [self.lon, self.lat]

    @classmethod
    def from_geojson_position(cls, position: Sequence[float]) -> Point:
        if len(position) < 2:
            raise InvalidCoordinateError(f"position needs [lon, lat], got {position!r}")
        return cls(lat=float(position[1]), lon=float(position[0]))


PointLike = Point | tuple[float, float]


def as_point(value: PointLike) -> Point:
    if isinstance(value, Point):
        return value
    try:
        lat, lon = value
    except (TypeError, ValueError) as exc:
        raise InvalidCoordinateError(f"expected Point or (lat, lon), got {value!r}") from exc
    return Point(lat, lon)


def _wrap_lon(lon: float) -> float:
    """Normalize longitude to [-180, 180)."""
    return (lon + 180.0) % 360.0 - 180.0


def haversine_km(a: PointLike, b: PointLike) -> float:
    """Great-circle distance between two points, in kilometres."""
    pa, pb = as_point(a), as_point(b)
    phi1, phi2 = math.radians(pa.lat), math.radians(pb.lat)
    d_phi = math.radians(pb.lat - pa.lat)
    d_lambda = math.radians(pb.lon - pa.lon)
    h = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(h)))


def distance(a: PointLike, b: PointLike, *, unit: Unit = "km") -> float:
    """Great-circle distance in ``unit`` (``km``, ``m`` or ``mi``)."""
    if unit not in _UNIT_FACTORS:
        raise InvalidCoordinateError(f"unknown unit {unit!r}; use km, m or mi")
    return haversine_km(a, b) * _UNIT_FACTORS[unit]


# Friendly alias.
distance_km = haversine_km


def initial_bearing_deg(a: PointLike, b: PointLike) -> float:
    """Initial great-circle bearing from ``a`` to ``b``, degrees 0..360.

    0 = north, 90 = east. Undefined (returns 0.0) when the points coincide.
    """
    pa, pb = as_point(a), as_point(b)
    if pa == pb:
        return 0.0
    phi1, phi2 = math.radians(pa.lat), math.radians(pb.lat)
    d_lambda = math.radians(pb.lon - pa.lon)
    y = math.sin(d_lambda) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(d_lambda)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


bearing_deg = initial_bearing_deg


def final_bearing_deg(a: PointLike, b: PointLike) -> float:
    """Bearing on arrival at ``b`` travelling the great circle from ``a``."""
    return (initial_bearing_deg(b, a) + 180.0) % 360.0


def destination_point(start: PointLike, bearing_deg: float, distance_km: float) -> Point:
    """Point reached travelling ``distance_km`` km along ``bearing_deg``°."""
    if not math.isfinite(bearing_deg):
        raise InvalidCoordinateError(f"bearing_deg must be finite, got {bearing_deg!r}")
    if not math.isfinite(distance_km) or distance_km < 0:
        raise InvalidCoordinateError(f"distance must be >= 0, got {distance_km!r}")
    origin = as_point(start)
    delta = distance_km / EARTH_RADIUS_KM
    theta = math.radians(bearing_deg % 360.0)
    phi1, lambda1 = math.radians(origin.lat), math.radians(origin.lon)
    sin_phi2 = math.sin(phi1) * math.cos(delta) + math.cos(phi1) * math.sin(delta) * math.cos(theta)
    phi2 = math.asin(max(-1.0, min(1.0, sin_phi2)))
    lambda2 = lambda1 + math.atan2(
        math.sin(theta) * math.sin(delta) * math.cos(phi1),
        math.cos(delta) - math.sin(phi1) * math.sin(phi2),
    )
    return Point(math.degrees(phi2), _wrap_lon(math.degrees(lambda2)))


def midpoint(a: PointLike, b: PointLike) -> Point:
    """Great-circle midpoint of two points."""
    pa, pb = as_point(a), as_point(b)
    phi1, phi2 = math.radians(pa.lat), math.radians(pb.lat)
    lambda1 = math.radians(pa.lon)
    d_lambda = math.radians(pb.lon - pa.lon)
    bx = math.cos(phi2) * math.cos(d_lambda)
    by = math.cos(phi2) * math.sin(d_lambda)
    phi_mid = math.atan2(
        math.sin(phi1) + math.sin(phi2),
        math.hypot(math.cos(phi1) + bx, by),
    )
    lambda_mid = lambda1 + math.atan2(by, math.cos(phi1) + bx)
    return Point(math.degrees(phi_mid), _wrap_lon(math.degrees(lambda_mid)))


@dataclass(frozen=True)
class BoundingBox:
    """Latitude/longitude box.

    When the box crosses the antimeridian, ``min_lon > max_lon`` and
    :attr:`crosses_antimeridian` is True; :meth:`contains` handles the wrap.
    """

    min_lat: float
    max_lat: float
    min_lon: float
    max_lon: float

    def __post_init__(self) -> None:
        if not (-90.0 <= self.min_lat <= self.max_lat <= 90.0):
            raise InvalidCoordinateError(f"invalid latitude range {self.min_lat}..{self.max_lat}")
        for lon in (self.min_lon, self.max_lon):
            if not -180.0 <= lon <= 180.0:
                raise InvalidCoordinateError(f"longitude {lon} out of range ±180")

    @property
    def crosses_antimeridian(self) -> bool:
        return self.min_lon > self.max_lon

    @property
    def center(self) -> Point:
        lon_span = (self.max_lon - self.min_lon) % 360.0
        return Point(
            (self.min_lat + self.max_lat) / 2,
            _wrap_lon(self.min_lon + lon_span / 2),
        )

    def contains(self, point: PointLike) -> bool:
        p = as_point(point)
        if not self.min_lat <= p.lat <= self.max_lat:
            return False
        if self.crosses_antimeridian:
            return p.lon >= self.min_lon or p.lon <= self.max_lon
        return self.min_lon <= p.lon <= self.max_lon

    def to_geojson_polygon(self) -> dict[str, object]:
        """Polygon geometry dict (a wrapping box becomes a wide polygon —
        split it yourself if your renderer cares about the antimeridian)."""
        ring = [
            [self.min_lon, self.min_lat],
            [self.max_lon, self.min_lat],
            [self.max_lon, self.max_lat],
            [self.min_lon, self.max_lat],
            [self.min_lon, self.min_lat],
        ]
        return {"type": "Polygon", "coordinates": [ring]}


def bounding_box(center: PointLike, radius_km: float) -> BoundingBox:
    """Smallest lat/lon box containing the circle of ``radius_km``.

    Suitable as a prefilter for radius queries: every point within the
    radius is inside the box, but corners of the box may be outside the
    circle — refine with :func:`haversine_km`.
    """
    if not math.isfinite(radius_km) or radius_km < 0:
        raise InvalidCoordinateError(f"radius_km must be >= 0, got {radius_km!r}")
    c = as_point(center)
    delta_lat = math.degrees(radius_km / EARTH_RADIUS_KM)
    min_lat = max(-90.0, c.lat - delta_lat)
    max_lat = min(90.0, c.lat + delta_lat)
    if min_lat <= -90.0 or max_lat >= 90.0:
        return BoundingBox(min_lat, max_lat, -180.0, 180.0)  # circle reaches a pole
    ratio = math.sin(radius_km / EARTH_RADIUS_KM) / math.cos(math.radians(c.lat))
    if ratio >= 1.0:
        return BoundingBox(min_lat, max_lat, -180.0, 180.0)
    delta_lon = math.degrees(math.asin(ratio))
    return BoundingBox(min_lat, max_lat, _wrap_lon(c.lon - delta_lon), _wrap_lon(c.lon + delta_lon))


def bbox_around_points(points: Iterable[PointLike]) -> BoundingBox:
    """Box enclosing all ``points`` (no antimeridian optimization)."""
    pts = [as_point(p) for p in points]
    if not pts:
        raise InvalidCoordinateError("bbox_around_points needs at least one point")
    return BoundingBox(
        min(p.lat for p in pts),
        max(p.lat for p in pts),
        min(p.lon for p in pts),
        max(p.lon for p in pts),
    )


def _on_segment(p: Point, a: Point, b: Point) -> bool:
    cross = (p.lon - a.lon) * (b.lat - a.lat) - (p.lat - a.lat) * (b.lon - a.lon)
    if abs(cross) > 1e-12:
        return False
    return (
        min(a.lat, b.lat) - 1e-12 <= p.lat <= max(a.lat, b.lat) + 1e-12
        and min(a.lon, b.lon) - 1e-12 <= p.lon <= max(a.lon, b.lon) + 1e-12
    )


def _ring_contains(point: Point, ring: Sequence[Point]) -> bool:
    """Ray casting in the lon/lat plane; boundary counts as inside.

    Planar approximation: fine for city/region-scale polygons, wrong for
    polygons spanning the antimeridian or a pole (split those first).
    """
    inside = False
    count = len(ring)
    for i in range(count):
        a, b = ring[i], ring[(i + 1) % count]
        if a == b:
            continue
        if _on_segment(point, a, b):
            return True
        if (a.lat > point.lat) != (b.lat > point.lat):
            lon_at_lat = a.lon + (point.lat - a.lat) * (b.lon - a.lon) / (b.lat - a.lat)
            if point.lon < lon_at_lat:
                inside = not inside
    return inside


def point_in_polygon(
    point: PointLike,
    polygon: Sequence[PointLike],
    *,
    holes: Sequence[Sequence[PointLike]] = (),
) -> bool:
    """True if ``point`` is inside ``polygon`` and outside every hole.

    The ring may be open or closed (first == last); boundary points count
    as inside, including hole boundaries counting as inside the hole
    (i.e. excluded). See :func:`_ring_contains` for planar limits.
    """
    p = as_point(point)
    ring = [as_point(v) for v in polygon]
    if len(ring) > 1 and ring[0] == ring[-1]:
        ring = ring[:-1]
    if len(ring) < 3:
        raise InvalidCoordinateError("polygon needs at least 3 distinct vertices")
    if not _ring_contains(p, ring):
        return False
    for hole in holes:
        hole_ring = [as_point(v) for v in hole]
        if len(hole_ring) > 1 and hole_ring[0] == hole_ring[-1]:
            hole_ring = hole_ring[:-1]
        if len(hole_ring) < 3:
            raise InvalidCoordinateError("hole needs at least 3 distinct vertices")
        if _ring_contains(p, hole_ring):
            return False
    return True
