"""Bookable resources (rooms, staff, equipment, ...)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .errors import InvalidResourceError


@dataclass(frozen=True)
class Resource:
    """Something that can be booked.

    ``capacity`` is how many overlapping appointments the resource accepts
    (1 for a person/room, more for a class). ``buffer_before`` /
    ``buffer_after`` pad every appointment for conflict detection (setup /
    cleanup time); buffers do not change the appointment's own times.
    ``timezone`` is an IANA name used to interpret availability windows.
    """

    name: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    capacity: int = 1
    buffer_before: timedelta = timedelta(0)
    buffer_after: timedelta = timedelta(0)
    timezone: str = "UTC"
    description: str = ""
    active: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise InvalidResourceError("resource name must be a non-empty string")
        if not isinstance(self.id, str) or not self.id.strip():
            raise InvalidResourceError("resource id must be a non-empty string")
        if (
            isinstance(self.capacity, bool)
            or not isinstance(self.capacity, int)
            or self.capacity < 1
        ):
            raise InvalidResourceError(f"capacity must be a positive int, got {self.capacity!r}")
        for label, buffer in (
            ("buffer_before", self.buffer_before),
            ("buffer_after", self.buffer_after),
        ):
            if not isinstance(buffer, timedelta) or buffer < timedelta(0):
                raise InvalidResourceError(f"{label} must be a non-negative timedelta")
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError, TypeError):
            raise InvalidResourceError(f"unknown timezone: {self.timezone!r}") from None

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)
