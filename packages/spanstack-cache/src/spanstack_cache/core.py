# Spanstack Cache core (Milestone 10): unified API over memory/file/SQLite/null
# backends, tags, counters, stampede protection, stale-while-revalidate.
#
# Redis/Memcached are PLANNED: stubs raise NotImplementedError; the
# CacheBackend protocol is the contract they will implement.
#
# Values stored in file/SQLite backends are pickled — only cache data your
# own application produced, never untrusted bytes (pickle deserialization).
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import os
import pickle
import sqlite3
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

_MISSING = object()


@dataclass
class CacheEntry:
    value: Any
    expires_at: float | None  # hard expiry (epoch); None = forever
    stale_at: float | None = None  # soft expiry for stale-while-revalidate
    tags: tuple[str, ...] = ()

    def is_expired(self, now: float) -> bool:
        return self.expires_at is not None and now >= self.expires_at

    def is_stale(self, now: float) -> bool:
        return self.stale_at is not None and now >= self.stale_at and not self.is_expired(now)


class CacheBackend(Protocol):
    """Storage contract. Redis/Memcached (PLANNED) implement this."""

    evictions: int

    def get_entry(self, key: str) -> CacheEntry | None: ...
    def set_entry(self, key: str, entry: CacheEntry) -> None: ...
    def delete(self, key: str) -> bool: ...
    def clear(self) -> int: ...
    def keys_with_tag(self, tag: str) -> list[str]: ...
    def increment(self, key: str, amount: float, ttl: float | None) -> float: ...
    def close(self) -> None: ...


class MemoryBackend:
    """Bounded LRU + TTL in-process cache."""

    def __init__(self, maxsize: int = 1000) -> None:
        if maxsize < 1:
            raise ValueError("maxsize must be >= 1")
        self.maxsize = maxsize
        self._data: OrderedDict[str, CacheEntry] = OrderedDict()
        self._lock = threading.RLock()
        self.evictions = 0

    def get_entry(self, key: str) -> CacheEntry | None:
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return None
            if entry.is_expired(time.time()):
                del self._data[key]
                return None
            self._data.move_to_end(key)
            return entry

    def set_entry(self, key: str, entry: CacheEntry) -> None:
        with self._lock:
            self._data[key] = entry
            self._data.move_to_end(key)
            while len(self._data) > self.maxsize:
                self._data.popitem(last=False)
                self.evictions += 1

    def delete(self, key: str) -> bool:
        with self._lock:
            return self._data.pop(key, None) is not None

    def clear(self) -> int:
        with self._lock:
            count = len(self._data)
            self._data.clear()
            return count

    def keys_with_tag(self, tag: str) -> list[str]:
        with self._lock:
            return [k for k, e in self._data.items() if tag in e.tags]

    def increment(self, key: str, amount: float, ttl: float | None) -> float:
        with self._lock:
            entry = self.get_entry(key)
            value = float(entry.value) + amount if entry else amount
            expires = (
                entry.expires_at if entry else (time.time() + ttl if ttl is not None else None)
            )
            tags = entry.tags if entry else ()
            self.set_entry(key, CacheEntry(value, expires, tags=tags))
            return value

    def close(self) -> None:
        self.clear()


class NullBackend:
    """Stores nothing (disable caching without changing call sites)."""

    evictions = 0

    def get_entry(self, key: str) -> CacheEntry | None:
        return None

    def set_entry(self, key: str, entry: CacheEntry) -> None:
        pass

    def delete(self, key: str) -> bool:
        return False

    def clear(self) -> int:
        return 0

    def keys_with_tag(self, tag: str) -> list[str]:
        return []

    def increment(self, key: str, amount: float, ttl: float | None) -> float:
        return amount

    def close(self) -> None:
        pass


class FileBackend:
    """One file per key, atomic write via temp-file + os.replace."""

    def __init__(self, directory: str | Path) -> None:
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.evictions = 0

    def _path(self, key: str) -> Path:
        digest = hashlib.sha256(key.encode()).hexdigest()
        return self.directory / f"{digest}.cache"

    def get_entry(self, key: str) -> CacheEntry | None:
        path = self._path(key)
        try:
            raw = path.read_bytes()
        except OSError:
            return None
        try:
            stored_key, entry = pickle.loads(raw)  # noqa: S301 - own cache files only
        except Exception:  # noqa: BLE001 - corrupt entry behaves as a miss
            with contextlib.suppress(OSError):
                path.unlink()
            return None
        if stored_key != key or entry.is_expired(time.time()):
            with contextlib.suppress(OSError):
                path.unlink()
            return None
        return entry  # type: ignore[return-value]

    def set_entry(self, key: str, entry: CacheEntry) -> None:
        path = self._path(key)
        tmp = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
        with self._lock:
            tmp.write_bytes(pickle.dumps((key, entry)))
            os.replace(tmp, path)  # atomic on POSIX and Windows

    def delete(self, key: str) -> bool:
        try:
            self._path(key).unlink()
            return True
        except OSError:
            return False

    def _all_entries(self) -> list[tuple[str, CacheEntry]]:
        entries = []
        for path in self.directory.glob("*.cache"):
            try:
                key, entry = pickle.loads(path.read_bytes())  # noqa: S301
            except Exception:  # noqa: BLE001
                continue
            entries.append((key, entry))
        return entries

    def clear(self) -> int:
        count = 0
        for path in self.directory.glob("*.cache"):
            with contextlib.suppress(OSError):
                path.unlink()
                count += 1
        return count

    def keys_with_tag(self, tag: str) -> list[str]:
        return [key for key, entry in self._all_entries() if tag in entry.tags]

    def increment(self, key: str, amount: float, ttl: float | None) -> float:
        with self._lock:
            entry = self.get_entry(key)
            value = float(entry.value) + amount if entry else amount
            expires = (
                entry.expires_at if entry else (time.time() + ttl if ttl is not None else None)
            )
            tags = entry.tags if entry else ()
            self.set_entry(key, CacheEntry(value, expires, tags=tags))
            return value

    def close(self) -> None:
        pass


class SQLiteBackend:
    """Persistent cache in a SQLite table (survives restarts)."""

    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._lock = threading.RLock()
        self.evictions = 0
        with self._lock:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS spanstack_cache ("
                "key TEXT PRIMARY KEY, value BLOB NOT NULL, expires_at REAL, "
                "stale_at REAL, tags TEXT NOT NULL DEFAULT '')"
            )
            self._conn.commit()

    def get_entry(self, key: str) -> CacheEntry | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT value, expires_at, stale_at, tags FROM spanstack_cache WHERE key=?",
                (key,),
            ).fetchone()
            if row is None:
                return None
            entry = CacheEntry(
                value=pickle.loads(row[0]),  # noqa: S301 - own cache rows only
                expires_at=row[1],
                stale_at=row[2],
                tags=tuple(t for t in row[3].split("\x1f") if t),
            )
            if entry.is_expired(time.time()):
                self.delete(key)
                return None
            return entry

    def set_entry(self, key: str, entry: CacheEntry) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO spanstack_cache (key, value, expires_at, stale_at, tags) "
                "VALUES (?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET "
                "value=excluded.value, expires_at=excluded.expires_at, "
                "stale_at=excluded.stale_at, tags=excluded.tags",
                (
                    key,
                    pickle.dumps(entry.value),
                    entry.expires_at,
                    entry.stale_at,
                    "\x1f".join(entry.tags),
                ),
            )
            self._conn.commit()

    def delete(self, key: str) -> bool:
        with self._lock:
            cursor = self._conn.execute("DELETE FROM spanstack_cache WHERE key=?", (key,))
            self._conn.commit()
            return cursor.rowcount > 0

    def clear(self) -> int:
        with self._lock:
            cursor = self._conn.execute("DELETE FROM spanstack_cache")
            self._conn.commit()
            return cursor.rowcount

    def keys_with_tag(self, tag: str) -> list[str]:
        with self._lock:
            rows = self._conn.execute("SELECT key, tags FROM spanstack_cache").fetchall()
            return [key for key, tags in rows if tag in tags.split("\x1f")]

    def increment(self, key: str, amount: float, ttl: float | None) -> float:
        with self._lock:
            entry = self.get_entry(key)
            value = float(entry.value) + amount if entry else amount
            expires = (
                entry.expires_at if entry else (time.time() + ttl if ttl is not None else None)
            )
            tags = entry.tags if entry else ()
            self.set_entry(key, CacheEntry(value, expires, tags=tags))
            return value

    def close(self) -> None:
        with self._lock:
            self._conn.close()


class _PlannedBackend:
    planned = True

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        raise NotImplementedError(
            f"{type(self).__name__} is PLANNED, not implemented in this milestone. "
            "Use MemoryBackend, FileBackend, SQLiteBackend or NullBackend; the "
            "CacheBackend protocol is the contract a future transport implements."
        )


class RedisBackend(_PlannedBackend):
    """PLANNED: Redis transport (not implemented)."""

    @staticmethod
    def redis_key(prefix: str, key: str) -> str:
        return f"{prefix}:{key}" if prefix else key


class MemcachedBackend(_PlannedBackend):
    """PLANNED: Memcached transport (not implemented)."""


@dataclass
class CacheStats:
    hits: int = 0
    misses: int = 0
    sets: int = 0
    deletes: int = 0
    stale_hits: int = 0
    evictions: int = 0

    @property
    def hit_rate(self) -> float:
        total = self.hits + self.misses
        return self.hits / total if total else 0.0


class TaggedCache:
    """View of a Cache scoped to tags (set/flush/forget within the tags)."""

    def __init__(self, cache: Cache, tags: tuple[str, ...]) -> None:
        self._cache = cache
        self._tags = tags

    def get(self, key: str, default: Any = None) -> Any:
        return self._cache.get(key, default)

    def set(self, key: str, value: Any, ttl: float | None = None) -> None:
        self._cache.set(key, value, ttl=ttl, tags=self._tags)

    def remember(self, key: str, ttl: float | None, factory: Callable[[], Any], **kw: Any) -> Any:
        return self._cache.remember(key, ttl, factory, tags=self._tags, **kw)

    def flush(self) -> int:
        """Delete every entry carrying any of these tags."""
        return self._cache.flush_tags(self._tags)


class Cache:
    """Unified cache API.

    ``remember`` is stampede-protected: concurrent callers for the same key
    compute once (per-key lock + double-check). With ``stale_ttl``, a stale
    entry is served immediately while one background refresh recomputes it
    (stale-while-revalidate); hard expiry is ``ttl + stale_ttl``.
    """

    def __init__(
        self,
        backend: CacheBackend | None = None,
        *,
        default_ttl: float | None = 300.0,
        prefix: str = "",
    ) -> None:
        self.backend: CacheBackend = backend or MemoryBackend()  # type: ignore[assignment]
        self.default_ttl = default_ttl
        self.prefix = prefix
        self._stats = CacheStats()
        self._stats_lock = threading.Lock()
        self._key_locks: dict[str, threading.Lock] = {}
        self._key_locks_guard = threading.Lock()
        self._async_locks: dict[str, asyncio.Lock] = {}
        self._refreshing: set[str] = set()

    def _full_key(self, key: str) -> str:
        return f"{self.prefix}:{key}" if self.prefix else key

    def _entry_for(
        self, value: Any, ttl: float | None, stale_ttl: float, tags: tuple[str, ...]
    ) -> CacheEntry:
        effective = self.default_ttl if ttl is None else ttl
        now = time.time()
        if effective is None:
            return CacheEntry(value, None, None, tags)
        stale_at = now + effective if stale_ttl > 0 else None
        return CacheEntry(value, now + effective + stale_ttl, stale_at, tags)

    def get(self, key: str, default: Any = None) -> Any:
        entry = self.backend.get_entry(self._full_key(key))
        with self._stats_lock:
            if entry is None:
                self._stats.misses += 1
            elif entry.is_stale(time.time()):
                self._stats.stale_hits += 1
                self._stats.hits += 1
            else:
                self._stats.hits += 1
        return default if entry is None else entry.value

    def has(self, key: str) -> bool:
        return self.backend.get_entry(self._full_key(key)) is not None

    def set(
        self,
        key: str,
        value: Any,
        ttl: float | None = None,
        *,
        tags: tuple[str, ...] = (),
        stale_ttl: float = 0.0,
    ) -> None:
        self.backend.set_entry(self._full_key(key), self._entry_for(value, ttl, stale_ttl, tags))
        with self._stats_lock:
            self._stats.sets += 1

    def delete(self, key: str) -> bool:
        deleted = self.backend.delete(self._full_key(key))
        if deleted:
            with self._stats_lock:
                self._stats.deletes += 1
        return deleted

    def flush(self) -> int:
        return self.backend.clear()

    def tags(self, tags: list[str] | tuple[str, ...]) -> TaggedCache:
        return TaggedCache(self, tuple(tags))

    def flush_tags(self, tags: tuple[str, ...]) -> int:
        keys: set[str] = set()
        for tag in tags:
            keys.update(self.backend.keys_with_tag(tag))
        return sum(1 for key in keys if self.backend.delete(key))

    def increment(self, key: str, amount: float = 1, ttl: float | None = None) -> float:
        effective = self.default_ttl if ttl is None else ttl
        return self.backend.increment(self._full_key(key), amount, effective)

    def decrement(self, key: str, amount: float = 1, ttl: float | None = None) -> float:
        return self.increment(key, -amount, ttl=ttl)

    def _lock_for(self, key: str) -> threading.Lock:
        with self._key_locks_guard:
            return self._key_locks.setdefault(key, threading.Lock())

    def remember(
        self,
        key: str,
        ttl: float | None,
        factory: Callable[[], Any],
        *,
        tags: tuple[str, ...] = (),
        stale_ttl: float = 0.0,
    ) -> Any:
        full = self._full_key(key)
        entry = self.backend.get_entry(full)
        now = time.time()
        if entry is not None and not entry.is_stale(now):
            with self._stats_lock:
                self._stats.hits += 1
            return entry.value
        if entry is not None and entry.is_stale(now):
            with self._stats_lock:
                self._stats.stale_hits += 1
                self._stats.hits += 1
            self._refresh_in_background(key, ttl, factory, tags, stale_ttl)
            return entry.value
        with self._lock_for(full):
            entry = self.backend.get_entry(full)  # double-check under lock
            if entry is not None and not entry.is_stale(time.time()):
                return entry.value
            with self._stats_lock:
                self._stats.misses += 1
            value = factory()
            self.set(key, value, ttl=ttl, tags=tags, stale_ttl=stale_ttl)
            return value

    def _refresh_in_background(
        self,
        key: str,
        ttl: float | None,
        factory: Callable[[], Any],
        tags: tuple[str, ...],
        stale_ttl: float,
    ) -> None:
        full = self._full_key(key)
        with self._key_locks_guard:
            if full in self._refreshing:
                return
            self._refreshing.add(full)

        def refresh() -> None:
            try:
                with self._lock_for(full):
                    value = factory()
                    self.set(key, value, ttl=ttl, tags=tags, stale_ttl=stale_ttl)
            except Exception:  # noqa: BLE001 - stale value remains servable
                pass
            finally:
                with self._key_locks_guard:
                    self._refreshing.discard(full)

        threading.Thread(target=refresh, daemon=True, name=f"cache-refresh-{key}").start()

    async def remember_async(
        self,
        key: str,
        ttl: float | None,
        factory: Callable[[], Any],
        *,
        tags: tuple[str, ...] = (),
        stale_ttl: float = 0.0,
    ) -> Any:
        """Async ``remember``; factory may be sync or async. Stampede-safe."""
        full = self._full_key(key)
        entry = self.backend.get_entry(full)
        now = time.time()
        if entry is not None and not entry.is_stale(now):
            with self._stats_lock:
                self._stats.hits += 1
            return entry.value
        if entry is not None and entry.is_stale(now):
            with self._stats_lock:
                self._stats.stale_hits += 1
                self._stats.hits += 1
            if full not in self._refreshing:
                self._refreshing.add(full)

                async def refresh() -> None:
                    try:
                        value = factory()
                        if asyncio.iscoroutine(value):
                            value = await value
                        self.set(key, value, ttl=ttl, tags=tags, stale_ttl=stale_ttl)
                    except Exception:  # noqa: BLE001
                        pass
                    finally:
                        self._refreshing.discard(full)

                asyncio.ensure_future(refresh())
            return entry.value
        lock = self._async_locks.setdefault(full, asyncio.Lock())
        async with lock:
            entry = self.backend.get_entry(full)
            if entry is not None and not entry.is_stale(time.time()):
                return entry.value
            with self._stats_lock:
                self._stats.misses += 1
            value = factory()
            if asyncio.iscoroutine(value):
                value = await value
            self.set(key, value, ttl=ttl, tags=tags, stale_ttl=stale_ttl)
            return value

    def stats(self) -> CacheStats:
        with self._stats_lock:
            snapshot = CacheStats(
                hits=self._stats.hits,
                misses=self._stats.misses,
                sets=self._stats.sets,
                deletes=self._stats.deletes,
                stale_hits=self._stats.stale_hits,
                evictions=getattr(self.backend, "evictions", 0),
            )
        return snapshot


@dataclass
class QueryCache:
    """ORM query-cache hook.

    The ORM integration point is intentionally a narrow interface: wrap any
    query executor callable with ``execute(key, factory)`` and invalidate by
    tag when models change (``invalidate(tag)``). A future spanstack-orm hook
    can call this from its query builder without the cache depending on the
    ORM (no circular dependency).
    """

    cache: Cache
    ttl: float | None = 60.0
    _tags: tuple[str, ...] = field(default=("orm-query",), repr=False)

    def execute(self, key: str, factory: Callable[[], Any], *, tags: tuple[str, ...] = ()) -> Any:
        return self.cache.remember(key, self.ttl, factory, tags=self._tags + tags)

    def invalidate(self, tag: str | None = None) -> int:
        return self.cache.flush_tags((tag,) if tag else self._tags)
