# Geo (`spanstack-geo`)

Status: **SUBSET (timezone)** (0.19.0-alpha). Package README is the source; mirrored here.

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

nyc = Point(40.7128, -74.0060)
london = Point(51.5074, -0.1278)
haversine_km(nyc, london)  # ~5570 km (spherical Earth)
geohash_encode(nyc, precision=6)  # cell id; geohash_neighbors() for adjacency
timezone_for(nyc)  # "America/New_York" (coarse subset, see below)
timezone_for(Point(0, -25))  # None — mid-Atlantic, not guessed

store = GeoStore("places.db")  # or ":memory:"
store.add(nyc, name="New York")
store.add(london, name="London")
store.within_radius(nyc, 6000)  # [NearbyPoint(... distance_km=0), London...]
store.nearest(nyc, k=1)

feature_collection([point_feature(nyc, {"name": "New York"})])
point_in_polygon(
    nyc,
    [(40, -75), (40, -73), (41, -73), (41, -75)],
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
  table of lat/lon *boxes* — 141 boxes / 140 IANA zones across
  the Americas, Europe, Africa, Asia, and Oceania, smallest box wins, unknown → `None`. Rectangles are
  wrong near borders and coverage is partial; it is a convenience
  fallback, not a boundary database. For production, plug a real
  dataset (e.g. `timezonefinder`) in behind the `TimezoneLookup`
  protocol / `CoarseTimezoneLookup(regions=...)`. Returns IANA names;
  offsets/DST belong to `zoneinfo`.
- **Countries**: `get_country("DE")` / `list_countries()` — 70-country
  ISO reference subset (alpha-2/3, capital, currency, languages,
  calling code). See docs/global.md.
