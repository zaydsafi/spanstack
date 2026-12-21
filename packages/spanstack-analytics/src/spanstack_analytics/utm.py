"""UTM campaign parameter parsing from URLs, query strings and mappings."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, urlparse

_FIELDS = ("source", "medium", "campaign", "term", "content")


@dataclass(frozen=True)
class UTMParams:
    """The five standard ``utm_*`` parameters; absent ones are ``None``."""

    source: str | None = None
    medium: str | None = None
    campaign: str | None = None
    term: str | None = None
    content: str | None = None

    @property
    def is_empty(self) -> bool:
        return all(getattr(self, name) is None for name in _FIELDS)

    def to_dict(self) -> dict[str, str]:
        return {name: value for name in _FIELDS if (value := getattr(self, name)) is not None}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> UTMParams | None:
        if not data:
            return None
        values: dict[str, str | None] = {}
        for name in _FIELDS:
            raw = data.get(name, data.get(f"utm_{name}"))
            values[name] = str(raw).strip() or None if raw is not None else None
        params = cls(**values)
        return None if params.is_empty else params


def parse_utm(url_or_query: str | None) -> UTMParams | None:
    """Parse ``utm_*`` parameters from a full URL or a bare query string.

    Returns ``None`` when no UTM parameter is present. Values are
    percent-decoded; the first occurrence wins for repeated keys.
    """
    if not url_or_query:
        return None
    query = urlparse(url_or_query).query if "://" in url_or_query else url_or_query.lstrip("?")
    if "=" not in query:
        return None
    parsed = parse_qs(query, keep_blank_values=False)
    values: dict[str, str | None] = {}
    for name in _FIELDS:
        found = parsed.get(f"utm_{name}")
        values[name] = found[0].strip() or None if found else None
    params = UTMParams(**values)
    return None if params.is_empty else params
