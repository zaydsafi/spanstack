"""Timezone-by-coordinates: a deliberately coarse subset.

This is an embedded table of ~140 latitude/longitude *boxes* for major
regions/cities on every continent (including Kabul / ``Asia/Kabul``),
smallest box wins. It is NOT a timezone boundary database:

- Boxes are rectangles, so places near borders — and enclaves, and the
  odd country that keeps a neighbour's time — can be wrong.
- Coverage is partial: oceans and unlisted regions return ``None``
  rather than a guess.
- It returns IANA names only; UTC offsets/DST are ``zoneinfo``'s job.

For production-grade lookup use a real boundary dataset (e.g. the
``timezonefinder`` package or tz-boundary-builder polygons). Swap it in
behind the :class:`TimezoneLookup` protocol without changing callers.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from .core import PointLike, as_point


@dataclass(frozen=True)
class TimezoneRegion:
    """One coarse box: IANA ``name``, human ``label``, lat/lon bounds."""

    name: str
    label: str
    min_lat: float
    max_lat: float
    min_lon: float
    max_lon: float

    @property
    def area(self) -> float:
        return (self.max_lat - self.min_lat) * (self.max_lon - self.min_lon)

    def contains(self, lat: float, lon: float) -> bool:
        return self.min_lat <= lat <= self.max_lat and self.min_lon <= lon <= self.max_lon


@dataclass(frozen=True)
class TimezoneMatch:
    name: str  # IANA name, e.g. "Asia/Kabul"
    label: str  # what the box represents, e.g. "Afghanistan (Kabul)"


@runtime_checkable
class TimezoneLookup(Protocol):
    """Anything that maps a point to an IANA timezone name or ``None``."""

    def lookup(self, point: PointLike) -> str | None: ...


def _region(
    name: str, label: str, min_lat: float, max_lat: float, min_lon: float, max_lon: float
) -> TimezoneRegion:
    return TimezoneRegion(name, label, min_lat, max_lat, min_lon, max_lon)


# Rough country/region boxes. Overlaps resolve to the smallest box, which
# is why e.g. Afghanistan wins over the larger Iran/Pakistan boxes inside
# its rectangle (and why border towns may still be misassigned).
DEFAULT_REGIONS: tuple[TimezoneRegion, ...] = (
    # --- Asia: Central / South / West ---
    _region("Asia/Kabul", "Afghanistan (Kabul)", 29.4, 38.5, 60.5, 73.0),
    _region("Asia/Tehran", "Iran (Tehran)", 25.0, 39.8, 44.0, 63.3),
    _region("Asia/Karachi", "Pakistan (Karachi)", 23.6, 37.1, 61.0, 75.5),
    _region("Asia/Dubai", "UAE/Oman (Dubai)", 22.0, 26.5, 51.0, 59.9),
    _region("Asia/Riyadh", "Saudi Arabia (Riyadh)", 16.0, 32.2, 34.5, 55.7),
    _region("Asia/Qatar", "Qatar (Doha)", 24.4, 26.2, 50.7, 51.7),
    _region("Asia/Bahrain", "Bahrain", 25.8, 26.3, 50.4, 50.9),
    _region("Asia/Kuwait", "Kuwait", 28.5, 30.1, 46.5, 48.5),
    _region("Asia/Baghdad", "Iraq (Baghdad)", 29.0, 37.4, 38.8, 48.6),
    _region("Asia/Jerusalem", "Israel/Palestine (Jerusalem)", 29.4, 33.4, 34.2, 35.9),
    _region("Asia/Amman", "Jordan (Amman)", 29.2, 33.4, 34.9, 39.3),
    _region("Asia/Beirut", "Lebanon (Beirut)", 33.0, 34.7, 35.1, 36.0),
    _region("Asia/Damascus", "Syria (Damascus)", 32.3, 37.3, 35.7, 42.4),
    _region("Asia/Istanbul", "Türkiye (Istanbul)", 35.8, 42.2, 25.7, 44.8),
    _region("Asia/Baku", "Azerbaijan (Baku)", 38.4, 41.9, 44.8, 50.4),
    _region("Asia/Tbilisi", "Georgia (Tbilisi)", 41.0, 43.6, 39.9, 46.7),
    _region("Asia/Yerevan", "Armenia (Yerevan)", 38.8, 41.3, 43.4, 46.8),
    _region("Asia/Ashgabat", "Turkmenistan (Ashgabat)", 37.3, 42.8, 52.4, 66.7),
    _region("Asia/Tashkent", "Uzbekistan (Tashkent)", 37.2, 45.6, 55.9, 73.2),
    _region("Asia/Dushanbe", "Tajikistan (Dushanbe)", 38.0, 41.1, 67.3, 75.2),
    _region("Asia/Bishkek", "Kyrgyzstan (Bishkek)", 39.2, 43.0, 70.0, 80.3),
    _region("Asia/Almaty", "Kazakhstan (Almaty)", 40.5, 55.5, 46.5, 87.5),
    _region("Asia/Kolkata", "India (Kolkata)", 6.5, 35.5, 68.0, 97.4),
    _region("Asia/Kathmandu", "Nepal (Kathmandu)", 27.0, 30.5, 80.0, 88.2),
    _region("Asia/Dhaka", "Bangladesh (Dhaka)", 20.5, 26.7, 88.0, 92.7),
    _region("Asia/Colombo", "Sri Lanka (Colombo)", 5.9, 9.9, 79.6, 81.9),
    # --- Asia: East / Southeast ---
    _region("Asia/Yangon", "Myanmar (Yangon)", 9.6, 28.5, 92.2, 98.5),
    _region("Asia/Bangkok", "Thailand/Vietnam (Bangkok)", 5.5, 23.5, 97.3, 109.5),
    _region("Asia/Phnom_Penh", "Cambodia (Phnom Penh)", 10.4, 14.7, 102.3, 106.2),
    _region("Asia/Ho_Chi_Minh", "Vietnam (Ho Chi Minh City)", 8.5, 23.4, 102.1, 109.5),
    _region("Asia/Singapore", "Singapore/Malaysia", 0.8, 7.5, 99.5, 104.6),
    _region("Asia/Jakarta", "Indonesia west (Jakarta)", -11.0, 6.0, 95.0, 114.5),
    _region("Asia/Makassar", "Indonesia central (Makassar)", -11.0, 2.0, 114.5, 125.0),
    _region("Asia/Jayapura", "Indonesia east (Jayapura)", -9.0, 0.0, 125.0, 141.0),
    _region("Asia/Manila", "Philippines (Manila)", 5.0, 18.7, 116.9, 126.6),
    _region("Asia/Hong_Kong", "Hong Kong", 22.1, 22.6, 113.8, 114.5),
    _region("Asia/Taipei", "Taiwan (Taipei)", 21.9, 25.3, 119.3, 122.1),
    _region("Asia/Shanghai", "China (Shanghai)", 18.0, 53.6, 73.5, 135.1),
    _region("Asia/Ulaanbaatar", "Mongolia (Ulaanbaatar)", 41.6, 52.2, 87.7, 120.0),
    _region("Asia/Seoul", "South Korea (Seoul)", 33.0, 39.5, 124.5, 130.0),
    _region("Asia/Tokyo", "Japan (Tokyo)", 30.0, 45.6, 129.0, 146.0),
    # --- Russia east of Moscow ---
    _region("Asia/Yekaterinburg", "Russia Urals (Yekaterinburg)", 51.0, 68.0, 48.0, 66.0),
    _region("Asia/Novosibirsk", "Russia west Siberia (Novosibirsk)", 53.0, 62.0, 66.0, 90.0),
    _region("Asia/Krasnoyarsk", "Russia central Siberia (Krasnoyarsk)", 51.0, 72.0, 78.0, 103.0),
    _region("Asia/Irkutsk", "Russia east Siberia (Irkutsk)", 51.0, 65.0, 95.0, 119.0),
    _region("Asia/Yakutsk", "Russia Yakutia (Yakutsk)", 55.0, 72.0, 119.0, 150.0),
    _region("Asia/Vladivostok", "Russia Far East (Vladivostok)", 42.0, 50.0, 130.0, 141.0),
    _region("Asia/Magadan", "Russia Magadan", 55.0, 70.0, 140.0, 162.0),
    _region("Asia/Kamchatka", "Russia Kamchatka", 50.0, 65.0, 155.0, 180.0),
    # --- Europe ---
    _region("Atlantic/Reykjavik", "Iceland (Reykjavik)", 63.2, 66.6, -24.6, -13.5),
    _region("Europe/Dublin", "Ireland (Dublin)", 51.4, 55.4, -10.5, -5.9),
    _region("Europe/London", "UK/Ireland (London)", 49.9, 58.7, -8.2, 1.8),
    _region("Europe/Lisbon", "Portugal (Lisbon)", 36.9, 42.2, -9.6, -6.2),
    _region("Europe/Madrid", "Spain (Madrid)", 37.0, 43.8, -9.5, 3.5),
    _region("Europe/Madrid", "Spain south (Andalusia)", 36.0, 37.8, -7.5, -1.5),
    _region("Europe/Paris", "France/Benelux/Spain (Paris)", 42.3, 51.1, -4.8, 8.2),
    _region("Europe/Berlin", "Germany/Poland (Berlin)", 47.3, 55.1, 5.9, 15.0),
    _region("Europe/Copenhagen", "Denmark (Copenhagen)", 54.5, 57.8, 8.0, 15.2),
    _region("Europe/Oslo", "Norway (Oslo)", 58.0, 71.0, 4.5, 31.0),
    _region("Europe/Stockholm", "Sweden (Stockholm)", 55.0, 69.0, 11.0, 24.0),
    _region("Europe/Helsinki", "Finland (Helsinki)", 59.5, 70.0, 19.5, 31.5),
    _region("Europe/Riga", "Baltics (Riga)", 54.5, 59.7, 20.9, 28.3),
    _region("Europe/Warsaw", "Poland (Warsaw)", 49.0, 55.0, 14.0, 24.2),
    _region("Europe/Prague", "Czechia (Prague)", 48.5, 50.9, 12.0, 18.9),
    _region("Europe/Vienna", "Austria (Vienna)", 46.4, 49.0, 9.5, 17.2),
    _region("Europe/Rome", "Italy (Rome)", 35.5, 47.1, 6.6, 18.5),
    _region("Europe/Belgrade", "Serbia/Balkans (Belgrade)", 41.8, 46.2, 18.8, 23.0),
    _region("Europe/Bucharest", "Romania (Bucharest)", 43.6, 48.3, 20.2, 29.7),
    _region("Europe/Sofia", "Bulgaria (Sofia)", 41.2, 44.2, 22.3, 28.6),
    _region("Europe/Athens", "Greece (Athens)", 34.8, 41.8, 19.3, 28.3),
    _region("Europe/Kyiv", "Ukraine (Kyiv)", 44.0, 52.4, 22.1, 40.2),
    _region("Europe/Minsk", "Belarus (Minsk)", 51.2, 56.2, 23.1, 32.8),
    _region("Europe/Moscow", "Russia west (Moscow)", 41.0, 68.0, 19.0, 60.0),
    # --- Africa ---
    _region("Africa/Casablanca", "Morocco (Casablanca)", 27.6, 35.9, -17.0, -1.0),
    _region("Africa/Algiers", "Algeria (Algiers)", 18.9, 37.1, -8.7, 12.0),
    _region("Africa/Tunis", "Tunisia (Tunis)", 30.2, 37.4, 7.5, 11.6),
    _region("Africa/Tripoli", "Libya (Tripoli)", 19.5, 33.2, 9.3, 25.2),
    _region("Africa/Cairo", "Egypt (Cairo)", 22.0, 31.7, 24.7, 36.9),
    _region("Africa/Khartoum", "Sudan (Khartoum)", 8.6, 22.2, 21.8, 38.6),
    _region("Africa/Addis_Ababa", "Ethiopia (Addis Ababa)", 3.4, 14.9, 32.9, 43.2),
    _region("Africa/Nairobi", "Kenya/East Africa (Nairobi)", -5.0, 5.0, 33.9, 42.0),
    _region("Africa/Dar_es_Salaam", "Tanzania (Dar es Salaam)", -11.8, -0.9, 29.3, 40.5),
    _region("Africa/Maputo", "Mozambique (Maputo)", -26.9, -10.4, 32.0, 40.9),
    _region("Africa/Harare", "Zimbabwe (Harare)", -22.5, -15.6, 25.2, 33.1),
    _region("Africa/Lusaka", "Zambia (Lusaka)", -18.1, -8.2, 21.9, 33.7),
    _region("Africa/Lubumbashi", "DR Congo east (Lubumbashi)", -13.5, -5.0, 22.0, 31.5),
    _region("Africa/Kinshasa", "DR Congo west (Kinshasa)", -13.5, 5.4, 12.2, 31.3),
    _region("Africa/Luanda", "Angola (Luanda)", -18.1, -4.4, 11.6, 24.1),
    _region("Africa/Windhoek", "Namibia (Windhoek)", -28.9, -16.9, 11.7, 20.3),
    _region("Africa/Gaborone", "Botswana (Gaborone)", -25.9, -17.8, 19.9, 29.4),
    _region("Africa/Johannesburg", "South Africa (Johannesburg)", -35.0, -22.0, 16.4, 33.0),
    _region("Indian/Antananarivo", "Madagascar (Antananarivo)", -25.7, -12.0, 43.2, 50.5),
    _region("Africa/Dakar", "Senegal (Dakar)", 12.3, 16.7, -17.6, -11.3),
    _region("Africa/Bamako", "Mali (Bamako)", 10.0, 25.0, -12.3, 4.3),
    _region("Africa/Abidjan", "Côte d'Ivoire (Abidjan)", 4.3, 10.7, -8.6, -2.5),
    _region("Africa/Accra", "Ghana (Accra)", 4.7, 11.2, -3.3, 1.2),
    _region("Africa/Lagos", "Nigeria/West Africa (Lagos)", 4.2, 13.9, 2.7, 15.0),
    _region("Africa/Ndjamena", "Chad (N'Djamena)", 7.0, 23.5, 13.4, 24.0),
    # --- Americas ---
    _region("America/Anchorage", "Alaska (Anchorage)", 51.0, 72.0, -180.0, -129.0),
    _region("Pacific/Honolulu", "Hawaii (Honolulu)", 18.0, 23.0, -161.0, -154.0),
    _region("America/Vancouver", "Canada west (Vancouver)", 49.0, 60.0, -140.0, -114.0),
    _region("America/Winnipeg", "Canada central (Winnipeg)", 49.0, 60.0, -102.0, -88.0),
    _region("America/Toronto", "Canada east (Toronto)", 41.7, 46.0, -83.0, -76.0),
    _region("America/Halifax", "Canada Atlantic (Halifax)", 43.0, 47.0, -71.0, -52.0),
    _region("America/St_Johns", "Newfoundland (St John's)", 46.0, 52.0, -60.0, -52.0),
    _region("America/New_York", "US East (New York)", 38.5, 45.0, -80.0, -66.9),
    _region("America/Chicago", "US Central (Chicago)", 35.0, 47.0, -97.0, -82.0),
    _region("America/Denver", "US Mountain (Denver)", 37.0, 45.0, -112.0, -102.0),
    _region("America/Phoenix", "Arizona (Phoenix)", 31.3, 37.0, -114.8, -109.0),
    _region("America/Los_Angeles", "US Pacific (Los Angeles)", 32.5, 42.0, -124.5, -114.0),
    _region("America/Mexico_City", "Mexico (Mexico City)", 14.5, 32.7, -117.0, -86.7),
    _region("America/Havana", "Cuba (Havana)", 19.8, 23.3, -85.0, -74.0),
    _region(
        "America/Santo_Domingo", "Dominican Republic (Santo Domingo)", 17.0, 20.0, -75.0, -68.0
    ),
    _region("America/Guatemala", "Central America (Guatemala City)", 7.0, 18.5, -92.5, -77.0),
    _region("America/Bogota", "Colombia (Bogotá)", -4.5, 12.5, -79.0, -66.8),
    _region("America/Caracas", "Venezuela (Caracas)", 0.5, 12.5, -73.5, -59.5),
    _region("America/Lima", "Peru (Lima)", -18.5, 0.0, -81.0, -68.5),
    _region("America/La_Paz", "Bolivia (La Paz)", -23.0, -9.5, -70.0, -57.5),
    _region("America/Manaus", "Brazil Amazon (Manaus)", -10.0, 5.0, -74.0, -52.0),
    _region("America/Sao_Paulo", "Brazil east (São Paulo)", -33.8, -2.0, -58.0, -34.8),
    _region("America/Asuncion", "Paraguay (Asunción)", -27.5, -19.3, -62.7, -54.2),
    _region("America/Montevideo", "Uruguay (Montevideo)", -35.0, -30.0, -58.0, -53.0),
    _region(
        "America/Argentina/Buenos_Aires", "Argentina (Buenos Aires)", -55.0, -21.8, -73.5, -53.6
    ),
    _region("America/Santiago", "Chile (Santiago)", -56.0, -17.5, -75.7, -66.4),
    # --- Oceania ---
    _region("Australia/Perth", "Australia west (Perth)", -35.2, -13.5, 112.9, 129.0),
    _region("Australia/Darwin", "Australia north (Darwin)", -26.0, -10.9, 129.0, 138.0),
    _region("Australia/Adelaide", "Australia central (Adelaide)", -38.0, -26.0, 129.0, 141.0),
    _region("Australia/Brisbane", "Australia Queensland (Brisbane)", -29.0, -10.7, 137.9, 153.6),
    _region("Australia/Melbourne", "Australia Victoria (Melbourne)", -39.2, -33.9, 140.9, 147.8),
    _region("Australia/Sydney", "Australia east (Sydney)", -39.2, -28.0, 141.0, 153.7),
    _region("Australia/Hobart", "Tasmania (Hobart)", -43.7, -40.6, 144.6, 148.5),
    _region("Pacific/Port_Moresby", "Papua New Guinea (Port Moresby)", -11.0, -1.0, 130.8, 150.9),
    _region("Pacific/Noumea", "New Caledonia (Nouméa)", -22.7, -19.9, 163.9, 167.3),
    _region("Pacific/Efate", "Vanuatu (Port Vila)", -20.0, -13.0, 166.5, 170.5),
    _region("Pacific/Fiji", "Fiji (Suva)", -19.0, -16.0, 177.0, 180.0),
    _region("Pacific/Auckland", "New Zealand (Auckland)", -47.3, -34.4, 166.4, 178.6),
    _region("Pacific/Guam", "Guam", 13.2, 13.7, 144.6, 145.0),
    _region("Pacific/Apia", "Samoa (Apia)", -14.1, -13.4, -172.8, -171.4),
    _region("Pacific/Tongatapu", "Tonga (Nuku'alofa)", -21.3, -20.9, -175.3, -174.9),
    _region("Pacific/Tahiti", "French Polynesia (Tahiti)", -17.9, -17.4, -149.9, -149.2),
    # --- Antarctica (one research-station box; the continent has no
    # single timezone and most of it returns None) ---
    _region("Antarctica/Palmer", "Antarctica (Palmer Station)", -65.0, -63.0, -64.0, -62.0),
)


class CoarseTimezoneLookup:
    """Box-table lookup; pass custom ``regions`` to extend/replace it."""

    def __init__(self, regions: Iterable[TimezoneRegion] = DEFAULT_REGIONS) -> None:
        # Smallest box first so specific regions beat broad neighbours.
        self.regions = tuple(sorted(regions, key=lambda region: region.area))

    def match(self, point: PointLike) -> TimezoneMatch | None:
        p = as_point(point)
        for region in self.regions:
            if region.contains(p.lat, p.lon):
                return TimezoneMatch(region.name, region.label)
        return None

    def lookup(self, point: PointLike) -> str | None:
        found = self.match(point)
        return found.name if found is not None else None


_DEFAULT_LOOKUP = CoarseTimezoneLookup()


def timezone_for(point: PointLike) -> str | None:
    """Coarse IANA timezone name for ``point``, or ``None`` if unlisted."""
    return _DEFAULT_LOOKUP.lookup(point)


def timezone_match(point: PointLike) -> TimezoneMatch | None:
    """Like :func:`timezone_for`, with the matched region's label."""
    return _DEFAULT_LOOKUP.match(point)


def supported_timezones() -> tuple[str, ...]:
    """IANA names in the embedded table, sorted."""
    return tuple(sorted({region.name for region in DEFAULT_REGIONS}))
