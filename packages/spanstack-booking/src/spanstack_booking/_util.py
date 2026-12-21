"""Shared internal helpers: timezone-aware requirement, overlap test."""

from __future__ import annotations

from datetime import datetime

from .errors import NaiveDatetimeError


def require_aware(value: datetime, what: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise NaiveDatetimeError(f"{what} must be a timezone-aware datetime, got {value!r}")
    return value


def overlaps(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> bool:
    """Half-open overlap: touching endpoints (``a_end == b_start``) do NOT overlap."""
    return a_start < b_end and b_start < a_end
