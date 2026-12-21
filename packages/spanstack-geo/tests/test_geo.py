# spanstack-geo: known-value distances/geohashes, GeoJSON, SQLite, timezones.
import json
import math

import pytest

from spanstack_geo import (
    BoundingBox,
    CoarseTimezoneLookup,
    GeoJSONError,
    GeoStore,
    InvalidCoordinateError,
    InvalidGeohashError,
    Point,
    TimezoneRegion,
    bbox_around_points,
    bounding_box,
    destination_point,
    distance,
    extract_points,
    feature,
    feature_collection,
    final_bearing_deg,
    geohash_bbox,
    geohash_decode,
    geohash_encode,
    geohash_neighbors,
    haversine_km,
    initial_bearing_deg,
    line_string_geometry,
    midpoint,
    parse_geojson,
    point_feature,
    point_geometry,
    point_in_polygon,
    polygon_geometry,
    supported_timezones,
    timezone_for,
    timezone_match,
    validate_geojson,
)

KABUL = Point(34.5328, 69.1655)
HERAT = Point(34.3529, 62.2040)
LONDON = Point(51.5074, -0.1278)
PARIS = Point(48.8566, 2.3522)


def test_point_validation_and_geojson_order():
    assert Point(10, 20).to_geojson_position() == [20.0, 10.0]
    assert Point.from_geojson_position([69.1655, 34.5328]) == KABUL
    assert tuple(KABUL) == (34.5328, 69.1655)
    for bad in [(91, 0), (0, 181), (float("nan"), 0), ("x", 0), (True, 0)]:
        with pytest.raises(InvalidCoordinateError):
            Point(*bad)  # type: ignore[arg-type]


def test_haversine_known_distances():
    assert haversine_km(LONDON, PARIS) == pytest.approx(343.6, abs=1.0)
    assert haversine_km((40.7128, -74.0060), (34.0522, -118.2437)) == pytest.approx(
        3936, abs=5
    )  # New York -> Los Angeles
    assert haversine_km(KABUL, HERAT) == pytest.approx(639, abs=3)
    assert haversine_km(KABUL, KABUL) == 0.0
    # Antipodal: half the circumference.
    assert haversine_km((0, 0), (0, 180)) == pytest.approx(math.pi * 6371.0088, rel=1e-6)
    # One degree of latitude.
    assert haversine_km((0, 0), (1, 0)) == pytest.approx(111.195, abs=0.01)


def test_distance_units():
    km = haversine_km(LONDON, PARIS)
    assert distance(LONDON, PARIS) == km
    assert distance(LONDON, PARIS, unit="m") == pytest.approx(km * 1000)
    assert distance(LONDON, PARIS, unit="mi") == pytest.approx(213.5, abs=1)
    with pytest.raises(InvalidCoordinateError):
        distance(LONDON, PARIS, unit="yards")  # type: ignore[arg-type]


def test_bearings():
    assert initial_bearing_deg((0, 0), (1, 0)) == pytest.approx(0.0)
    assert initial_bearing_deg((0, 0), (0, 1)) == pytest.approx(90.0)
    assert initial_bearing_deg((0, 0), (-1, 0)) == pytest.approx(180.0)
    assert initial_bearing_deg((0, 0), (0, -1)) == pytest.approx(270.0)
    assert initial_bearing_deg(KABUL, KABUL) == 0.0
    # London -> Paris heads roughly south-east.
    assert 140 < initial_bearing_deg(LONDON, PARIS) < 155
    assert 140 < final_bearing_deg(LONDON, PARIS) < 160


def test_destination_point_round_trip():
    dest = destination_point(KABUL, 270, 100)  # 100 km west
    assert haversine_km(KABUL, dest) == pytest.approx(100, abs=0.01)
    assert initial_bearing_deg(KABUL, dest) == pytest.approx(270, abs=0.1)
    north = destination_point((0, 0), 0, 111.195)
    assert north.lat == pytest.approx(1.0, abs=1e-3) and north.lon == pytest.approx(0, abs=1e-9)
    # Crossing the antimeridian wraps longitude.
    wrapped = destination_point((0, 179.9), 90, 30)
    assert wrapped.lon < -179.0
    with pytest.raises(InvalidCoordinateError):
        destination_point(KABUL, 0, -5)


def test_midpoint():
    assert midpoint((0, 0), (0, 2)) == Point(0, 1)
    mid = midpoint(LONDON, PARIS)
    assert haversine_km(LONDON, mid) == pytest.approx(haversine_km(mid, PARIS), abs=0.01)


def test_bounding_box_contains_circle():
    box = bounding_box(KABUL, 50)
    assert box.contains(KABUL)
    assert box.contains(destination_point(KABUL, 45, 49))
    assert not box.contains(destination_point(KABUL, 0, 60))
    assert not box.crosses_antimeridian


def test_bounding_box_antimeridian_and_pole():
    box = bounding_box((0, 179.9), 50)
    assert box.crosses_antimeridian and box.min_lon > box.max_lon
    assert box.contains((0, -179.95)) and box.contains((0, 179.95))
    assert not box.contains((0, 170))
    polar = bounding_box((89.5, 0), 200)
    assert polar.max_lat == 90.0 and polar.min_lon == -180.0 and polar.max_lon == 180.0
    with pytest.raises(InvalidCoordinateError):
        bounding_box(KABUL, -1)
    with pytest.raises(InvalidCoordinateError):
        BoundingBox(10, 5, 0, 1)


def test_bbox_around_points():
    box = bbox_around_points([KABUL, HERAT, LONDON])
    assert box.min_lat == HERAT.lat and box.max_lat == LONDON.lat
    assert box.min_lon == LONDON.lon and box.max_lon == KABUL.lon
    with pytest.raises(InvalidCoordinateError):
        bbox_around_points([])


SQUARE = [(0, 0), (0, 10), (10, 10), (10, 0)]  # (lat, lon)


def test_point_in_polygon():
    assert point_in_polygon((5, 5), SQUARE)
    assert not point_in_polygon((15, 5), SQUARE)
    assert not point_in_polygon((5, -1), SQUARE)
    assert point_in_polygon((0, 5), SQUARE)  # boundary counts as inside
    assert point_in_polygon((5, 5), [*SQUARE, SQUARE[0]])  # closed ring ok


def test_point_in_polygon_with_hole():
    hole = [(4, 4), (4, 6), (6, 6), (6, 4)]
    assert not point_in_polygon((5, 5), SQUARE, holes=[hole])
    assert point_in_polygon((2, 5), SQUARE, holes=[hole])
    with pytest.raises(InvalidCoordinateError):
        point_in_polygon((5, 5), [(0, 0), (1, 1)])


def test_geohash_known_vectors():
    # Canonical examples (Wikipedia "Geohash").
    assert geohash_encode((42.6, -5.6), 5) == "ezs42"
    assert geohash_encode((57.64911, 10.40744), 11) == "u4pruydqqvj"
    center = geohash_decode("u4pruydqqvj")
    assert center.lat == pytest.approx(57.64911, abs=1e-4)
    assert center.lon == pytest.approx(10.40744, abs=1e-4)
    assert geohash_encode(KABUL, 6) == "tw1hmy"


def test_geohash_round_trip_and_bbox():
    for precision in (1, 4, 6, 9, 12):
        hashed = geohash_encode(KABUL, precision)
        assert len(hashed) == precision
        assert geohash_bbox(hashed).contains(KABUL)
        assert geohash_encode(geohash_decode(hashed), precision) == hashed
    # Longer hash = prefix extension.
    assert geohash_encode(KABUL, 8).startswith(geohash_encode(KABUL, 5))


def test_geohash_neighbors_adjacent():
    hashed = geohash_encode(KABUL, 6)
    neighbors = geohash_neighbors(hashed)
    assert set(neighbors) == {"n", "ne", "e", "se", "s", "sw", "w", "nw"}
    assert len(set(neighbors.values())) == 8
    box, east = geohash_bbox(hashed), geohash_bbox(neighbors["e"])
    assert east.min_lon == pytest.approx(box.max_lon)
    north = geohash_bbox(neighbors["n"])
    assert north.min_lat == pytest.approx(box.max_lat)
    # Neighbor-of-neighbor comes back.
    assert geohash_neighbors(neighbors["e"])["w"] == hashed


def test_geohash_neighbors_wrap_antimeridian():
    hashed = geohash_encode((0, 179.999), 5)
    east = geohash_neighbors(hashed)["e"]
    assert geohash_decode(east).lon < -179.0


def test_geohash_invalid():
    # "a" is outside the geohash alphabet; the last is over max precision.
    for bad in ("", "a", "ezjmg!", "u4pruydqqvjxx"):
        with pytest.raises(InvalidGeohashError):
            geohash_decode(bad)
    with pytest.raises(InvalidCoordinateError):
        geohash_encode(KABUL, 0)
    with pytest.raises(InvalidCoordinateError):
        geohash_encode(KABUL, 13)


def test_geojson_builders():
    assert point_geometry(KABUL) == {"type": "Point", "coordinates": [69.1655, 34.5328]}
    feat = point_feature(KABUL, {"name": "Kabul"}, feature_id="kbl")
    assert feat["type"] == "Feature" and feat["id"] == "kbl"
    assert feat["properties"] == {"name": "Kabul"}
    collection = feature_collection([feat, point_feature(HERAT)])
    assert collection["type"] == "FeatureCollection"
    assert len(collection["features"]) == 2
    line = line_string_geometry([KABUL, HERAT])
    assert line["coordinates"][0] == [69.1655, 34.5328]
    polygon = polygon_geometry(SQUARE, holes=[[(4, 4), (4, 6), (6, 6), (6, 4)]])
    assert polygon["coordinates"][0][0] == polygon["coordinates"][0][-1]  # closed
    assert len(polygon["coordinates"]) == 2
    validate_geojson(collection)
    validate_geojson(feature(polygon))


def test_geojson_parse_and_extract():
    doc = feature_collection([point_feature(KABUL, {"name": "Kabul"}), point_feature(HERAT)])
    parsed = parse_geojson(json.dumps(doc))
    assert extract_points(parsed) == [KABUL, HERAT]
    assert extract_points(point_geometry(PARIS)) == [PARIS]
    multi = {"type": "MultiPoint", "coordinates": [[0, 0], [1, 1]]}
    assert extract_points(multi) == [Point(0, 0), Point(1, 1)]


@pytest.mark.parametrize(
    "doc",
    [
        {"type": "Point", "coordinates": [200, 0]},  # lon out of range
        {"type": "Point", "coordinates": [0]},  # too short
        {"type": "LineString", "coordinates": [[0, 0]]},  # needs 2+
        {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1]]]},  # unclosed
        {"type": "FeatureCollection", "features": [{"type": "Point", "coordinates": [0, 0]}]},
        {"type": "Nope", "coordinates": []},
        {"coordinates": [0, 0]},
        "not a document",
    ],
)
def test_geojson_invalid(doc):
    with pytest.raises(GeoJSONError):
        parse_geojson(doc)  # type: ignore[arg-type]
    with pytest.raises(GeoJSONError):
        parse_geojson("{not json")


@pytest.fixture()
def store():
    geo_store = GeoStore()
    geo_store.add(KABUL, name="Kabul", point_id="kabul", metadata={"pop": "4.6M"})
    geo_store.add(HERAT, name="Herat", point_id="herat")
    geo_store.add(Point(34.5553, 69.2075), name="Kabul Airport", point_id="kbl-airport")
    geo_store.add(LONDON, name="London", point_id="london")
    yield geo_store
    geo_store.close()


def test_store_crud(store):
    assert store.count() == 4
    assert store.get("kabul").metadata == {"pop": "4.6M"}
    assert store.get("nope") is None
    assert store.delete("london") and not store.delete("london")
    assert [p.name for p in store.all()] == ["Herat", "Kabul", "Kabul Airport"]
    with pytest.raises(Exception, match="duplicate"):
        store.add(KABUL, point_id="kabul")
    store.add(KABUL, name="Kabul City", point_id="kabul", replace=True)
    assert store.get("kabul").name == "Kabul City"


def test_store_within_radius_sorted(store):
    near = store.within_radius(KABUL, 10)
    assert [p.id for p in near] == ["kabul", "kbl-airport"]
    assert near[0].distance_km == 0.0
    assert 4 < near[1].distance_km < 6
    wider = store.within_radius(KABUL, 700)
    assert [p.id for p in wider] == ["kabul", "kbl-airport", "herat"]
    assert store.within_radius(KABUL, 700, limit=1)[0].id == "kabul"
    assert store.within_radius(Point(0, -25), 100) == []


def test_store_radius_antimeridian():
    with GeoStore() as geo_store:
        geo_store.add((0, -179.95), name="west-side", point_id="w")
        geo_store.add((0, 170), name="far", point_id="f")
        found = geo_store.within_radius((0, 179.95), 30)
        assert [p.id for p in found] == ["w"]


def test_store_nearest(store):
    assert store.nearest(KABUL, k=2)[1].id == "kbl-airport"
    assert store.nearest(LONDON)[0].id == "london"
    assert len(store.nearest(KABUL, k=99)) == 4
    with GeoStore() as empty:
        assert empty.nearest(KABUL) == []
    with pytest.raises(InvalidCoordinateError):
        store.nearest(KABUL, k=0)


def test_store_persists_to_disk(tmp_path):
    path = tmp_path / "places.db"
    with GeoStore(path) as geo_store:
        geo_store.add(KABUL, name="Kabul", point_id="kabul")
    with GeoStore(path) as reopened:
        assert reopened.get("kabul").point == KABUL


def test_timezone_known_cities():
    assert timezone_for(KABUL) == "Asia/Kabul"
    assert timezone_for(HERAT) == "Asia/Kabul"
    assert timezone_for(LONDON) == "Europe/London"
    assert timezone_for(PARIS) == "Europe/Paris"
    assert timezone_for((40.7128, -74.0060)) == "America/New_York"
    assert timezone_for((35.6762, 139.6503)) == "Asia/Tokyo"
    assert timezone_for((-33.8688, 151.2093)) == "Australia/Sydney"
    assert timezone_for((25.2048, 55.2708)) == "Asia/Dubai"
    assert timezone_for((28.6139, 77.2090)) == "Asia/Kolkata"
    match = timezone_match(KABUL)
    assert match is not None and "Kabul" in match.label


def test_timezone_unknown_is_none():
    assert timezone_for((0, -25)) is None  # mid-Atlantic
    assert timezone_for((0, -150)) is None  # mid-Pacific
    assert timezone_for((-20, 80)) is None  # Indian Ocean
    assert timezone_match((0, -25)) is None
    assert "Asia/Kabul" in supported_timezones()
    assert len(supported_timezones()) >= 30


def test_timezone_custom_lookup_smallest_box_wins():
    lookup = CoarseTimezoneLookup(
        [
            TimezoneRegion("Big/Zone", "big", 0, 50, 0, 50),
            TimezoneRegion("Small/Zone", "small", 10, 20, 10, 20),
        ]
    )
    assert lookup.lookup((15, 15)) == "Small/Zone"
    assert lookup.lookup((30, 30)) == "Big/Zone"
    assert lookup.lookup((-10, -10)) is None
