"""SQLite-backed point store with radius / nearest queries.

Radius queries prefilter with a latitude/longitude bounding box in SQL
(indexed), then refine candidates with exact haversine distance in Python
and sort nearest-first. That is plenty for thousands-to-millions of points
on one node; it is not a spatial index (no R-tree/PostGIS) and a radius
covering most of the table degrades to a scan.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from .core import Point, PointLike, as_point, bounding_box, haversine_km
from .errors import GeoStoreError, InvalidCoordinateError


@dataclass(frozen=True)
class StoredPoint:
    id: str
    name: str
    point: Point
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class NearbyPoint:
    id: str
    name: str
    point: Point
    distance_km: float
    metadata: Mapping[str, Any] = field(default_factory=dict)


class GeoStore:
    """Named points in SQLite (``path=":memory:"`` by default)."""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self._conn = sqlite3.connect(str(path))
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS geo_points (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL DEFAULT '',
                lat REAL NOT NULL,
                lon REAL NOT NULL,
                metadata TEXT NOT NULL DEFAULT '{}'
            );
            CREATE INDEX IF NOT EXISTS geo_points_lat ON geo_points (lat);
            CREATE INDEX IF NOT EXISTS geo_points_lon ON geo_points (lon);
            """
        )
        self._conn.commit()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._conn.close()

    def add(
        self,
        point: PointLike,
        *,
        name: str = "",
        point_id: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        replace: bool = False,
    ) -> str:
        """Insert a point; returns its id (generated when not given)."""
        p = as_point(point)
        pid = point_id if point_id is not None else uuid.uuid4().hex
        try:
            meta_json = json.dumps(dict(metadata) if metadata else {})
        except (TypeError, ValueError) as exc:
            raise GeoStoreError(f"metadata must be JSON-serializable: {exc}") from exc
        verb = "INSERT OR REPLACE" if replace else "INSERT"
        try:
            with self._conn:
                self._conn.execute(
                    f"{verb} INTO geo_points (id, name, lat, lon, metadata) VALUES (?, ?, ?, ?, ?)",
                    (pid, name, p.lat, p.lon, meta_json),
                )
        except sqlite3.IntegrityError as exc:
            raise GeoStoreError(f"duplicate point id: {pid!r}") from exc
        return pid

    def add_many(self, points: Iterable[tuple[PointLike, str] | StoredPoint]) -> list[str]:
        """Insert ``(point, name)`` pairs or :class:`StoredPoint`\\ s."""
        ids: list[str] = []
        for item in points:
            if isinstance(item, StoredPoint):
                ids.append(
                    self.add(item.point, name=item.name, point_id=item.id, metadata=item.metadata)
                )
            else:
                point, name = item
                ids.append(self.add(point, name=name))
        return ids

    def get(self, point_id: str) -> StoredPoint | None:
        row = self._conn.execute("SELECT * FROM geo_points WHERE id = ?", (point_id,)).fetchone()
        return self._to_stored(row) if row is not None else None

    def delete(self, point_id: str) -> bool:
        with self._conn:
            cursor = self._conn.execute("DELETE FROM geo_points WHERE id = ?", (point_id,))
        return cursor.rowcount > 0

    def count(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) AS n FROM geo_points").fetchone()
        return int(row["n"])

    def all(self) -> list[StoredPoint]:
        rows = self._conn.execute("SELECT * FROM geo_points ORDER BY name, id").fetchall()
        return [self._to_stored(row) for row in rows]

    def within_radius(
        self,
        center: PointLike,
        radius_km: float,
        *,
        limit: int | None = None,
    ) -> list[NearbyPoint]:
        """Points within ``radius_km`` of ``center``, nearest first."""
        if limit is not None and limit < 0:
            raise InvalidCoordinateError(f"limit must be >= 0, got {limit}")
        c = as_point(center)
        box = bounding_box(c, radius_km)  # also validates radius_km
        if box.crosses_antimeridian:
            lon_clause = "(lon >= ? OR lon <= ?)"
        else:
            lon_clause = "lon BETWEEN ? AND ?"
        rows = self._conn.execute(
            f"SELECT * FROM geo_points WHERE lat BETWEEN ? AND ? AND {lon_clause}",
            (box.min_lat, box.max_lat, box.min_lon, box.max_lon),
        ).fetchall()
        nearby: list[NearbyPoint] = []
        for row in rows:
            stored = self._to_stored(row)
            dist = haversine_km(c, stored.point)
            if dist <= radius_km:
                nearby.append(
                    NearbyPoint(stored.id, stored.name, stored.point, dist, stored.metadata)
                )
        nearby.sort(key=lambda item: (item.distance_km, item.id))
        return nearby[:limit] if limit is not None else nearby

    def nearest(self, center: PointLike, k: int = 1) -> list[NearbyPoint]:
        """The ``k`` closest points (expanding-radius search)."""
        if k < 1:
            raise InvalidCoordinateError(f"k must be >= 1, got {k}")
        total = self.count()
        if total == 0:
            return []
        radius = 10.0
        while True:
            found = self.within_radius(center, radius)
            if len(found) >= min(k, total) or radius >= 40_000.0:
                return found[:k]
            radius *= 4

    @staticmethod
    def _to_stored(row: sqlite3.Row) -> StoredPoint:
        return StoredPoint(
            id=row["id"],
            name=row["name"],
            point=Point(row["lat"], row["lon"]),
            metadata=json.loads(row["metadata"]),
        )


# Alias: some callers think in points, not geo.
PointStore = GeoStore
