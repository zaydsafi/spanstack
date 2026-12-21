"""Errors for spanstack-geo."""


class GeoError(Exception):
    """Base error for this package."""


class InvalidCoordinateError(GeoError, ValueError):
    """Latitude/longitude or a related numeric input is out of range."""


class InvalidGeohashError(GeoError, ValueError):
    """A geohash string contains characters outside the base32 alphabet."""


class GeoJSONError(GeoError, ValueError):
    """A GeoJSON document does not match the validated subset."""


class GeoStoreError(GeoError):
    """SQLite point-store failure (duplicate id, unknown id, ...)."""


class UnknownCountryError(GeoError, ValueError):
    """Country code/name is not in the embedded reference subset."""
