"""GeoJSON (RFC 7946) builders and a validating parser for a subset.

Supported geometry types: Point, MultiPoint, LineString, MultiLineString,
Polygon, MultiPolygon, GeometryCollection, plus Feature and
FeatureCollection. Positions are ``[lon, lat]`` (GeoJSON order — the
opposite of :class:`~spanstack_geo.core.Point` fields) and are range
checked. Polygon rings must be closed with at least 4 positions.
Altitude (a third position element) is accepted and preserved by the
parser, ignored by point extraction.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from .core import Point, PointLike, as_point
from .errors import GeoJSONError

GEOMETRY_TYPES = frozenset(
    {
        "Point",
        "MultiPoint",
        "LineString",
        "MultiLineString",
        "Polygon",
        "MultiPolygon",
        "GeometryCollection",
    }
)


def point_geometry(point: PointLike) -> dict[str, Any]:
    return {"type": "Point", "coordinates": as_point(point).to_geojson_position()}


def line_string_geometry(points: Sequence[PointLike]) -> dict[str, Any]:
    if len(points) < 2:
        raise GeoJSONError("LineString needs at least 2 points")
    return {
        "type": "LineString",
        "coordinates": [as_point(p).to_geojson_position() for p in points],
    }


def polygon_geometry(
    ring: Sequence[PointLike],
    *,
    holes: Sequence[Sequence[PointLike]] = (),
) -> dict[str, Any]:
    """Polygon from an open or closed outer ring plus optional hole rings."""
    rings = [_closed_ring(ring), *(_closed_ring(hole) for hole in holes)]
    return {"type": "Polygon", "coordinates": rings}


def _closed_ring(ring: Sequence[PointLike]) -> list[list[float]]:
    positions = [as_point(p).to_geojson_position() for p in ring]
    if positions and positions[0] != positions[-1]:
        positions.append(list(positions[0]))
    if len(positions) < 4:
        raise GeoJSONError("polygon ring needs at least 3 distinct vertices")
    return positions


def feature(
    geometry: Mapping[str, Any] | None,
    properties: Mapping[str, Any] | None = None,
    *,
    feature_id: str | int | None = None,
) -> dict[str, Any]:
    """Wrap a geometry dict (validated) in a Feature."""
    if geometry is not None:
        validate_geojson(geometry)
    result: dict[str, Any] = {
        "type": "Feature",
        "geometry": dict(geometry) if geometry is not None else None,
        "properties": dict(properties) if properties is not None else {},
    }
    if feature_id is not None:
        result["id"] = feature_id
    return result


def point_feature(
    point: PointLike,
    properties: Mapping[str, Any] | None = None,
    *,
    feature_id: str | int | None = None,
) -> dict[str, Any]:
    return feature(point_geometry(point), properties, feature_id=feature_id)


def feature_collection(features: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    validated = []
    for item in features:
        validate_geojson(item)
        if item.get("type") != "Feature":
            raise GeoJSONError("FeatureCollection members must be Features")
        validated.append(dict(item))
    return {"type": "FeatureCollection", "features": validated}


def parse_geojson(document: str | Mapping[str, Any]) -> dict[str, Any]:
    """Parse (if text) and validate a GeoJSON document; returns it as dict."""
    if isinstance(document, str):
        try:
            document = json.loads(document)
        except ValueError as exc:
            raise GeoJSONError(f"invalid JSON: {exc}") from exc
    validate_geojson(document)
    return dict(document)


def validate_geojson(document: Any) -> None:
    """Raise :class:`GeoJSONError` unless ``document`` is in the subset."""
    if not isinstance(document, Mapping):
        raise GeoJSONError(f"GeoJSON document must be an object, got {type(document).__name__}")
    kind = document.get("type")
    if kind == "Feature":
        geometry = document.get("geometry")
        if geometry is not None:
            validate_geojson(geometry)
            if geometry.get("type") not in GEOMETRY_TYPES:
                raise GeoJSONError("Feature geometry must be a geometry object")
        properties = document.get("properties")
        if properties is not None and not isinstance(properties, Mapping):
            raise GeoJSONError("Feature properties must be an object or null")
    elif kind == "FeatureCollection":
        features = document.get("features")
        if not isinstance(features, list):
            raise GeoJSONError("FeatureCollection needs a features array")
        for item in features:
            validate_geojson(item)
            if not isinstance(item, Mapping) or item.get("type") != "Feature":
                raise GeoJSONError("FeatureCollection members must be Features")
    elif kind == "GeometryCollection":
        geometries = document.get("geometries")
        if not isinstance(geometries, list):
            raise GeoJSONError("GeometryCollection needs a geometries array")
        for item in geometries:
            validate_geojson(item)
            if not isinstance(item, Mapping) or item.get("type") not in GEOMETRY_TYPES:
                raise GeoJSONError("GeometryCollection members must be geometries")
    elif kind in GEOMETRY_TYPES:
        _validate_coordinates(kind, document.get("coordinates"))
    else:
        raise GeoJSONError(f"unsupported GeoJSON type: {kind!r}")


def _validate_position(position: Any) -> None:
    if not isinstance(position, (list, tuple)) or len(position) < 2:
        raise GeoJSONError(f"position must be [lon, lat, ...], got {position!r}")
    lon, lat = position[0], position[1]
    for value in position:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise GeoJSONError(f"position values must be numbers, got {position!r}")
    if not -180.0 <= lon <= 180.0 or not -90.0 <= lat <= 90.0:
        raise GeoJSONError(f"position out of range: {position!r}")


def _validate_coordinates(kind: str, coordinates: Any) -> None:
    if kind == "Point":
        _validate_position(coordinates)
        return
    if not isinstance(coordinates, list) or not coordinates:
        raise GeoJSONError(f"{kind} needs a non-empty coordinates array")
    if kind in ("MultiPoint", "LineString"):
        for position in coordinates:
            _validate_position(position)
        if kind == "LineString" and len(coordinates) < 2:
            raise GeoJSONError("LineString needs at least 2 positions")
    elif kind in ("MultiLineString", "Polygon"):
        for part in coordinates:
            _validate_coordinates("LineString" if kind == "MultiLineString" else "_Ring", part)
    elif kind == "MultiPolygon":
        for polygon in coordinates:
            _validate_coordinates("Polygon", polygon)
    elif kind == "_Ring":
        for position in coordinates:
            _validate_position(position)
        if len(coordinates) < 4 or list(coordinates[0]) != list(coordinates[-1]):
            raise GeoJSONError("polygon ring must be closed with at least 4 positions")


def extract_points(document: str | Mapping[str, Any]) -> list[Point]:
    """All Point/MultiPoint positions in a document, as :class:`Point`\\ s.

    Line/polygon vertices are not included — this is for point datasets
    (a FeatureCollection of places, typically).
    """
    parsed = parse_geojson(document)
    points: list[Point] = []

    def walk(node: Mapping[str, Any]) -> None:
        kind = node.get("type")
        if kind == "Point":
            points.append(Point.from_geojson_position(node["coordinates"]))
        elif kind == "MultiPoint":
            points.extend(Point.from_geojson_position(c) for c in node["coordinates"])
        elif kind == "Feature":
            if node.get("geometry"):
                walk(node["geometry"])
        elif kind == "FeatureCollection":
            for item in node["features"]:
                walk(item)
        elif kind == "GeometryCollection":
            for item in node["geometries"]:
                walk(item)

    walk(parsed)
    return points
