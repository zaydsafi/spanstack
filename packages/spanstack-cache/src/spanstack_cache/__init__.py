# Spanstack Cache (Milestone 10): unified cache API with memory/file/SQLite/
# null backends, tags, counters, stampede protection and HTTP middleware.
# Redis/Memcached are PLANNED (stubs raise NotImplementedError).
from spanstack_cache.core import (
    Cache,
    CacheBackend,
    CacheEntry,
    CacheStats,
    FileBackend,
    MemcachedBackend,
    MemoryBackend,
    NullBackend,
    QueryCache,
    RedisBackend,
    SQLiteBackend,
    TaggedCache,
)
from spanstack_cache.middleware import HttpCacheMiddleware, etag_for

__version__ = "0.25.0-alpha"

__all__ = [
    "Cache",
    "CacheBackend",
    "CacheEntry",
    "CacheStats",
    "FileBackend",
    "HttpCacheMiddleware",
    "MemcachedBackend",
    "MemoryBackend",
    "NullBackend",
    "QueryCache",
    "RedisBackend",
    "SQLiteBackend",
    "TaggedCache",
    "__version__",
    "etag_for",
]
