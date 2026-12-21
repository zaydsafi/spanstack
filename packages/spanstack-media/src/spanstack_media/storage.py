"""Storage backend protocol (duck-typed) and an in-memory backend.

Any object with ``put(key, data)``, ``get(key) -> bytes`` and
``delete(key)`` methods satisfies :class:`StorageBackend`; no inheritance
is required, so filesystem/object-store adapters can be plugged in.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from .errors import StorageError


@runtime_checkable
class StorageBackend(Protocol):
    """Minimal byte-storage contract used by the media registry."""

    def put(self, key: str, data: bytes) -> None:
        """Store ``data`` under ``key``, replacing any previous value."""
        ...

    def get(self, key: str) -> bytes:
        """Return the bytes stored under ``key`` (raise if missing)."""
        ...

    def delete(self, key: str) -> None:
        """Remove ``key`` if present."""
        ...


class InMemoryStorage:
    """Dict-backed storage backend; data lives only for the process."""

    def __init__(self) -> None:
        self._data: dict[str, bytes] = {}

    def put(self, key: str, data: bytes) -> None:
        if not isinstance(key, str) or not key:
            raise StorageError("storage key must be a non-empty string")
        if not isinstance(data, (bytes, bytearray)):
            raise StorageError("storage data must be bytes")
        self._data[key] = bytes(data)

    def get(self, key: str) -> bytes:
        try:
            return self._data[key]
        except KeyError:
            raise StorageError(f"no stored object for key {key!r}") from None

    def delete(self, key: str) -> None:
        self._data.pop(key, None)

    def keys(self) -> tuple[str, ...]:
        return tuple(sorted(self._data))

    def __contains__(self, key: object) -> bool:
        return key in self._data

    def __len__(self) -> int:
        return len(self._data)
