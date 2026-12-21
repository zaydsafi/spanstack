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
    UnknownCountryError,
    bbox_around_points,
    bounding_box,
    countries_by_currency,
    countries_by_language,
    destination_point,
    distance,
    extract_points,
    feature,
    feature_collection,
    final_bearing_deg,
    find_country,
    geohash_bbox,
    geohash_decode,
    geohash_encode,
    geohash_neighbors,
    get_country,
    haversine_km,
    initial_bearing_deg,
    is_known_country,
    line_string_geometry,
    list_countries,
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


# Major-city samples per continent; coordinates are city centers and the
# expected zone is that city's IANA zone. Boxes are coarse, so border
# towns are deliberately not sampled here.
TIMEZONE_SAMPLES = [
    # Americas
    ((61.22, -149.90), "America/Anchorage"),
    ((21.31, -157.86), "Pacific/Honolulu"),
    ((49.28, -123.12), "America/Vancouver"),
    ((43.65, -79.38), "America/Toronto"),
    ((41.88, -87.63), "America/Chicago"),
    ((34.05, -118.24), "America/Los_Angeles"),
    ((19.43, -99.13), "America/Mexico_City"),
    ((23.11, -82.37), "America/Havana"),
    ((4.71, -74.07), "America/Bogota"),
    ((-12.05, -77.04), "America/Lima"),
    ((-23.55, -46.63), "America/Sao_Paulo"),
    ((-34.60, -58.38), "America/Argentina/Buenos_Aires"),
    ((-33.45, -70.67), "America/Santiago"),
    # Europe
    ((64.15, -21.94), "Atlantic/Reykjavik"),
    ((53.35, -6.26), "Europe/Dublin"),
    ((38.72, -9.14), "Europe/Lisbon"),
    ((40.42, -3.70), "Europe/Madrid"),
    ((52.52, 13.40), "Europe/Berlin"),
    ((52.23, 21.01), "Europe/Warsaw"),
    ((50.08, 14.42), "Europe/Prague"),
    ((48.21, 16.37), "Europe/Vienna"),
    ((41.90, 12.50), "Europe/Rome"),
    ((37.98, 23.73), "Europe/Athens"),
    ((44.43, 26.10), "Europe/Bucharest"),
    ((50.45, 30.52), "Europe/Kyiv"),
    ((53.90, 27.56), "Europe/Minsk"),
    ((55.76, 37.62), "Europe/Moscow"),
    ((59.33, 18.07), "Europe/Stockholm"),
    ((59.91, 10.75), "Europe/Oslo"),
    ((60.17, 24.94), "Europe/Helsinki"),
    ((55.68, 12.57), "Europe/Copenhagen"),
    ((56.95, 24.11), "Europe/Riga"),
    # Africa
    ((33.57, -7.59), "Africa/Casablanca"),
    ((36.75, 3.06), "Africa/Algiers"),
    ((36.80, 10.18), "Africa/Tunis"),
    ((32.90, 13.19), "Africa/Tripoli"),
    ((30.04, 31.24), "Africa/Cairo"),
    ((15.60, 32.53), "Africa/Khartoum"),
    ((9.03, 38.74), "Africa/Addis_Ababa"),
    ((-1.29, 36.82), "Africa/Nairobi"),
    ((-6.79, 39.28), "Africa/Dar_es_Salaam"),
    ((-25.97, 32.58), "Africa/Maputo"),
    ((-17.82, 31.05), "Africa/Harare"),
    ((-4.32, 15.31), "Africa/Kinshasa"),
    ((-8.84, 13.23), "Africa/Luanda"),
    ((-22.56, 17.07), "Africa/Windhoek"),
    ((-26.20, 28.05), "Africa/Johannesburg"),
    ((-18.91, 47.52), "Indian/Antananarivo"),
    ((14.72, -17.47), "Africa/Dakar"),
    ((12.64, -8.00), "Africa/Bamako"),
    ((5.60, -0.19), "Africa/Accra"),
    ((6.52, 3.37), "Africa/Lagos"),
    # Asia
    ((35.69, 51.39), "Asia/Tehran"),
    ((33.31, 44.36), "Asia/Baghdad"),
    ((31.95, 35.93), "Asia/Amman"),
    ((41.01, 28.98), "Asia/Istanbul"),
    ((40.41, 49.87), "Asia/Baku"),
    ((41.72, 44.78), "Asia/Tbilisi"),
    ((37.95, 58.38), "Asia/Ashgabat"),
    ((41.31, 69.24), "Asia/Tashkent"),
    ((38.56, 68.79), "Asia/Dushanbe"),
    ((42.87, 74.59), "Asia/Bishkek"),
    ((43.24, 76.89), "Asia/Almaty"),
    ((27.71, 85.32), "Asia/Kathmandu"),
    ((23.81, 90.41), "Asia/Dhaka"),
    ((6.93, 79.86), "Asia/Colombo"),
    ((16.84, 96.17), "Asia/Yangon"),
    ((13.76, 100.50), "Asia/Bangkok"),
    ((11.54, 104.92), "Asia/Phnom_Penh"),
    ((10.82, 106.63), "Asia/Ho_Chi_Minh"),
    ((1.35, 103.82), "Asia/Singapore"),
    ((-6.21, 106.85), "Asia/Jakarta"),
    ((-5.15, 119.43), "Asia/Makassar"),
    ((14.60, 120.98), "Asia/Manila"),
    ((22.32, 114.17), "Asia/Hong_Kong"),
    ((25.03, 121.57), "Asia/Taipei"),
    ((39.90, 116.40), "Asia/Shanghai"),
    ((47.92, 106.92), "Asia/Ulaanbaatar"),
    ((37.57, 126.98), "Asia/Seoul"),
    ((25.29, 51.53), "Asia/Qatar"),
    ((24.71, 46.68), "Asia/Riyadh"),
    ((24.86, 67.00), "Asia/Karachi"),
    ((56.84, 60.65), "Asia/Yekaterinburg"),
    ((55.01, 82.93), "Asia/Novosibirsk"),
    ((52.29, 104.28), "Asia/Irkutsk"),
    ((62.03, 129.73), "Asia/Yakutsk"),
    ((43.12, 131.89), "Asia/Vladivostok"),
    ((53.02, 158.65), "Asia/Kamchatka"),
    # Oceania
    ((-31.95, 115.86), "Australia/Perth"),
    ((-12.46, 130.84), "Australia/Darwin"),
    ((-34.93, 138.60), "Australia/Adelaide"),
    ((-27.47, 153.03), "Australia/Brisbane"),
    ((-37.81, 144.96), "Australia/Melbourne"),
    ((-42.88, 147.33), "Australia/Hobart"),
    ((-36.85, 174.76), "Pacific/Auckland"),
    ((-18.14, 178.44), "Pacific/Fiji"),
    ((-9.44, 147.15), "Pacific/Port_Moresby"),
    ((-13.85, -171.75), "Pacific/Apia"),
]


@pytest.mark.parametrize(("point", "expected"), TIMEZONE_SAMPLES)
def test_timezone_major_cities_worldwide(point, expected):
    assert timezone_for(point) == expected


def test_timezone_table_is_global_subset():
    zones = supported_timezones()
    assert len(zones) >= 120
    for prefix in ("America/", "Europe/", "Africa/", "Asia/", "Australia/", "Pacific/"):
        assert any(zone.startswith(prefix) for zone in zones), prefix
    # Oceans / poles stay honestly unknown rather than guessed.
    assert timezone_for((0, 0)) is None
    assert timezone_for((-90, 0)) is None
    assert timezone_for((85, 0)) is None


def test_country_lookup_by_code_and_name():
    afghanistan = get_country("AF")
    assert afghanistan.alpha3 == "AFG"
    assert afghanistan.name == "Afghanistan"
    assert afghanistan.capital == "Kabul"
    assert afghanistan.currency == "AFN"
    assert afghanistan.languages == ("ps", "fa")
    assert afghanistan.calling_code == "+93"
    assert get_country("afg") == afghanistan
    assert get_country("Afghanistan") == afghanistan
    assert get_country("JP").currency == "JPY"
    assert get_country("de").capital == "Berlin"
    assert is_known_country("BR") and not is_known_country("XX")
    assert find_country("XX") is None
    assert find_country(None) is None  # type: ignore[arg-type]
    with pytest.raises(UnknownCountryError):
        get_country("XX")


def test_country_reference_subset_shape():
    countries = list_countries()
    assert len(countries) >= 60
    assert len({c.alpha2 for c in countries}) == len(countries)
    assert len({c.alpha3 for c in countries}) == len(countries)
    for country in countries:
        assert len(country.alpha2) == 2 and len(country.alpha3) == 3
        assert len(country.currency) == 3
        assert country.capital and country.languages
        assert country.calling_code.startswith("+")
        assert country.calling_code[1:].isdigit()
    names = [c.name for c in countries]
    assert names == sorted(names)


def test_countries_by_currency_and_language():
    euro = {c.alpha2 for c in countries_by_currency("eur")}
    assert {"DE", "FR", "ES", "IT", "NL", "IE"} <= euro
    assert [c.alpha2 for c in countries_by_currency("AFN")] == ["AF"]
    assert countries_by_currency("XXX") == []
    assert {c.alpha2 for c in countries_by_language("ps")} == {"AF"}
    assert {c.alpha2 for c in countries_by_language("fa")} == {"AF", "IR"}
    assert {"ES", "MX", "AR", "CO", "CL", "PE"} <= {c.alpha2 for c in countries_by_language("es")}
    assert countries_by_language("xx") == []
