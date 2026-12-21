"""Timezone-by-coordinates: a deliberately coarse subset.

This is a small embedded table of latitude/longitude *boxes* for major
regions/cities (including Kabul / ``Asia/Kabul``), smallest box wins.
It is NOT a timezone boundary database:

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
    _region("Asia/Kabul", "Afghanistan (Kabul)", 29.4, 38.5, 60.5, 73.0),
    _region("Asia/Tehran", "Iran (Tehran)", 25.0, 39.8, 44.0, 63.3),
    _region("Asia/Karachi", "Pakistan (Karachi)", 23.6, 37.1, 61.0, 75.5),
    _region("Asia/Dubai", "UAE/Oman (Dubai)", 22.0, 26.5, 51.0, 59.9),
    _region("Asia/Riyadh", "Saudi Arabia (Riyadh)", 16.0, 32.2, 34.5, 55.7),
    _region("Asia/Istanbul", "Türkiye (Istanbul)", 35.8, 42.2, 25.7, 44.8),
    _region("Asia/Kolkata", "India (Kolkata)", 6.5, 35.5, 68.0, 97.4),
    _region("Asia/Dhaka", "Bangladesh (Dhaka)", 20.5, 26.7, 88.0, 92.7),
    _region("Asia/Bangkok", "Thailand/Vietnam (Bangkok)", 5.5, 23.5, 97.3, 109.5),
    _region("Asia/Singapore", "Singapore/Malaysia", 0.8, 7.5, 99.5, 104.6),
    _region("Asia/Jakarta", "Indonesia west (Jakarta)", -11.0, 6.0, 95.0, 114.5),
    _region("Asia/Shanghai", "China (Shanghai)", 18.0, 53.6, 73.5, 135.1),
    _region("Asia/Tokyo", "Japan (Tokyo)", 30.0, 45.6, 129.0, 146.0),
    _region("Asia/Seoul", "South Korea (Seoul)", 33.0, 39.5, 124.5, 130.0),
    _region("Asia/Almaty", "Kazakhstan (Almaty)", 40.5, 55.5, 46.5, 87.5),
    _region("Europe/London", "UK/Ireland (London)", 49.9, 58.7, -8.2, 1.8),
    _region("Europe/Paris", "France/Benelux/Spain (Paris)", 42.3, 51.1, -4.8, 8.2),
    _region("Europe/Berlin", "Germany/Poland (Berlin)", 47.3, 55.1, 5.9, 15.0),
    _region("Europe/Rome", "Italy (Rome)", 35.5, 47.1, 6.6, 18.5),
    _region("Europe/Moscow", "Russia west (Moscow)", 41.0, 68.0, 19.0, 60.0),
    _region("Europe/Kyiv", "Ukraine (Kyiv)", 44.0, 52.4, 22.1, 40.2),
    _region("Africa/Cairo", "Egypt (Cairo)", 22.0, 31.7, 24.7, 36.9),
    _region("Africa/Lagos", "Nigeria/West Africa (Lagos)", 4.2, 13.9, 2.7, 15.0),
    _region("Africa/Nairobi", "Kenya/East Africa (Nairobi)", -5.0, 5.0, 33.9, 42.0),
    _region("Africa/Johannesburg", "South Africa (Johannesburg)", -35.0, -22.0, 16.4, 33.0),
    _region("America/New_York", "US East (New York)", 38.5, 45.0, -80.0, -66.9),
    _region("America/Toronto", "Canada east (Toronto)", 41.7, 46.0, -83.0, -76.0),
    _region("America/Chicago", "US Central (Chicago)", 35.0, 47.0, -97.0, -82.0),
    _region("America/Denver", "US Mountain (Denver)", 37.0, 45.0, -112.0, -102.0),
    _region("America/Phoenix", "Arizona (Phoenix)", 31.3, 37.0, -114.8, -109.0),
    _region("America/Los_Angeles", "US Pacific (Los Angeles)", 32.5, 42.0, -124.5, -114.0),
    _region("America/Mexico_City", "Mexico (Mexico City)", 14.5, 32.7, -117.0, -86.7),
    _region("America/Sao_Paulo", "Brazil east (São Paulo)", -33.8, -2.0, -58.0, -34.8),
    _region("America/Santiago", "Chile (Santiago)", -56.0, -17.5, -75.7, -66.4),
    _region("Australia/Perth", "Australia west (Perth)", -35.2, -13.5, 112.9, 129.0),
    _region("Australia/Sydney", "Australia east (Sydney)", -39.2, -25.0, 141.0, 153.7),
    _region("Pacific/Auckland", "New Zealand (Auckland)", -47.3, -34.4, 166.4, 178.6),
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
