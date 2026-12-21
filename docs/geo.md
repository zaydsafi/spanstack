# Geo (`spanstack-geo`)

Status: **SUBSET (timezone)** (0.17.0-alpha). Package README is the source; mirrored here.

Geography helpers for Spanstack. Stdlib-only (SQLite included).
`Point` is `(lat, lon)`; GeoJSON positions are `[lon, lat]` — the
builders convert for you.

```python
from spanstack_geo import (
    GeoStore,
    Point,
    geohash_encode,
    haversine_km,
    point_in_polygon,
    point_feature,
    feature_collection,
    timezone_for,
)

kabul = Point(34.5328, 69.1655)
herat = Point(34.3529, 62.2040)
haversine_km(kabul, herat)  # ~639 km (spherical Earth)
geohash_encode(kabul, precision=6)  # cell id; geohash_neighbors() for adjacency
timezone_for(kabul)  # "Asia/Kabul" (coarse subset, see below)
timezone_for(Point(0, -25))  # None — mid-Atlantic, not guessed

store = GeoStore("places.db")  # or ":memory:"
store.add(kabul, name="Kabul")
store.add(herat, name="Herat")
store.within_radius(kabul, 700)  # [NearbyPoint(... distance_km=0), Herat...]
store.nearest(kabul, k=1)

feature_collection([point_feature(kabul, {"name": "Kabul"})])
point_in_polygon(
    kabul,
    [(34, 68), (34, 70), (35, 70), (35, 68)],
    holes=[[(34.4, 69.0), (34.4, 69.3), (34.6, 69.3), (34.6, 69.0)]],
)
```

- **Core**: `haversine_km` / `distance(unit="km"|"m"|"mi")`,
  `initial_bearing_deg` / `final_bearing_deg`, `destination_point`,
  `midpoint`, `bounding_box(center, radius_km)` (antimeridian- and
  pole-aware, `min_lon > max_lon` when wrapping), `bbox_around_points`,
  `point_in_polygon` with holes (ray casting, boundary = inside).
  Spherical Earth (R = 6371.0088 km): up to ~0.5% vs geodesic distance.
  Point-in-polygon is planar in lon/lat — split antimeridian/pole
  polygons first.
- **Geohash**: `geohash_encode` / `geohash_decode` (cell center) /
  `geohash_bbox` / `geohash_neighbors` (8 directions, wraps longitude,
  reflects over poles). Precision 1–12.
- **GeoJSON**: `point_geometry`, `line_string_geometry`,
  `polygon_geometry` (auto-closes rings, holes supported), `feature`,
  `point_feature`, `feature_collection`, plus `parse_geojson` /
  `validate_geojson` for the Point/MultiPoint/LineString/
  MultiLineString/Polygon/MultiPolygon/GeometryCollection/Feature/
  FeatureCollection subset (positions range-checked, rings must be
  closed) and `extract_points`.
- **SQLite store**: `GeoStore` with named points + JSON metadata,
  `within_radius` (bounding-box prefilter in SQL, exact haversine
  refine, nearest-first) and `nearest(k)`. One-node scale; not a
  spatial index.
- **Timezone subset — read this**: `timezone_for` uses a small embedded
  table of lat/lon *boxes* for ~37 major regions/cities (incl.
  `Asia/Kabul`), smallest box wins, unknown → `None`. Rectangles are
  wrong near borders and coverage is partial; it is a convenience
  fallback, not a boundary database. For production, plug a real
  dataset (e.g. `timezonefinder`) in behind the `TimezoneLookup`
  protocol / `CoarseTimezoneLookup(regions=...)`. Returns IANA names;
  offsets/DST belong to `zoneinfo`.
