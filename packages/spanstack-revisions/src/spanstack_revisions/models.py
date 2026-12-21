"""Revision record, errors and the MISSING sentinel."""

from __future__ import annotations

import copy
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any


class RevisionError(Exception):
    """Base error for spanstack-revisions."""


class RevisionNotFoundError(RevisionError):
    """The requested entity or version does not exist (or was pruned)."""


class _Missing:
    """Sentinel for "field absent" in diffs and blame (distinct from None)."""

    _instance: _Missing | None = None

    def __new__(cls) -> _Missing:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "MISSING"

    def __bool__(self) -> bool:
        return False

    def __copy__(self) -> _Missing:
        return self

    def __deepcopy__(self, memo: dict) -> _Missing:
        return self


MISSING = _Missing()


def ensure_utc(value: datetime) -> datetime:
    """Return ``value`` as an aware UTC datetime (naive input assumed UTC)."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


@dataclass(frozen=True)
class Revision:
    """One immutable snapshot of an entity record."""

    entity_type: str
    entity_id: str
    version: int
    data: dict[str, Any]
    author: str | None = None
    message: str | None = None
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    restored_from: int | None = None

    def snapshot(self) -> dict[str, Any]:
        """A deep copy of the record; mutating it cannot corrupt the store."""
        return copy.deepcopy(self.data)

    def to_dict(self) -> dict[str, Any]:
        return {
            "entity_type": self.entity_type,
            "entity_id": self.entity_id,
            "version": self.version,
            "data": copy.deepcopy(self.data),
            "author": self.author,
            "message": self.message,
            "timestamp": ensure_utc(self.timestamp).isoformat(),
            "restored_from": self.restored_from,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> Revision:
        stamp = raw["timestamp"]
        if isinstance(stamp, str):
            stamp = datetime.fromisoformat(stamp)
        return cls(
            entity_type=str(raw["entity_type"]),
            entity_id=str(raw["entity_id"]),
            version=int(raw["version"]),
            data=copy.deepcopy(dict(raw["data"])),
            author=raw.get("author"),
            message=raw.get("message"),
            timestamp=ensure_utc(stamp),
            restored_from=raw.get("restored_from"),
        )
