"""The analytics event record."""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from .errors import InvalidEventError
from .utm import UTMParams

PAGEVIEW = "pageview"


def ensure_utc(moment: datetime) -> datetime:
    """Return ``moment`` as an aware UTC datetime (naive input assumed UTC)."""
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


@dataclass(frozen=True)
class Event:
    """One tracked event: a pageview (``name == "pageview"``) or a custom event.

    ``properties`` must be JSON-serializable so every store can persist it.
    ``ip`` is expected to already be privacy-processed by the tracker; the
    record itself stores whatever it is given.
    """

    name: str
    visitor_id: str
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    event_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    session_id: str | None = None
    path: str | None = None
    referrer: str | None = None
    utm: UTMParams | None = None
    properties: Mapping[str, Any] = field(default_factory=dict)
    ip: str | None = None

    def __post_init__(self) -> None:
        if not self.name or not self.name.strip():
            raise InvalidEventError("event name must be non-empty")
        if not self.visitor_id or not str(self.visitor_id).strip():
            raise InvalidEventError("visitor_id must be non-empty")
        object.__setattr__(self, "name", self.name.strip())
        object.__setattr__(self, "visitor_id", str(self.visitor_id))
        object.__setattr__(self, "timestamp", ensure_utc(self.timestamp))
        props = dict(self.properties)
        try:
            json.dumps(props)
        except (TypeError, ValueError) as exc:
            raise InvalidEventError("properties must be JSON-serializable") from exc
        object.__setattr__(self, "properties", props)

    @property
    def is_pageview(self) -> bool:
        return self.name == PAGEVIEW

    @property
    def kind(self) -> str:
        return "pageview" if self.is_pageview else "custom"

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "name": self.name,
            "kind": self.kind,
            "visitor_id": self.visitor_id,
            "session_id": self.session_id,
            "timestamp": self.timestamp.isoformat(),
            "path": self.path,
            "referrer": self.referrer,
            "utm": self.utm.to_dict() if self.utm else None,
            "properties": dict(self.properties),
            "ip": self.ip,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Event:
        raw_ts = data["timestamp"]
        timestamp = (
            datetime.fromisoformat(raw_ts) if isinstance(raw_ts, str) else ensure_utc(raw_ts)
        )
        return cls(
            name=str(data["name"]),
            visitor_id=str(data["visitor_id"]),
            timestamp=timestamp,
            event_id=str(data.get("event_id") or uuid.uuid4().hex),
            session_id=data.get("session_id"),
            path=data.get("path"),
            referrer=data.get("referrer"),
            utm=UTMParams.from_dict(data.get("utm")),
            properties=dict(data.get("properties") or {}),
            ip=data.get("ip"),
        )
