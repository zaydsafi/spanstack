# spanstack-cache

Unified caching for Spanstack (Milestone 10). Stdlib-only.

- API: `get/set/delete/has/remember/remember_async/tags/increment/
  decrement/flush`, stats (hits/misses/stale/evictions, hit rate).
- Backends: `MemoryBackend` (bounded LRU + TTL), `FileBackend` (atomic
  write), `SQLiteBackend` (persistent), `NullBackend`. Redis/Memcached are
  **PLANNED** — stubs raise `NotImplementedError`; the `CacheBackend`
  protocol is the contract.
- Stampede protection: per-key lock + double-check in `remember`;
  stale-while-revalidate via `stale_ttl` (serve stale, refresh in
  background).
- `HttpCacheMiddleware`: GET response caching with ETag / If-None-Match
  304 handling, `x-cache: HIT|MISS`.
- `QueryCache`: ORM query-cache hook interface (wrap a query executor,
  invalidate by tag) without a circular ORM dependency.

Note: file/SQLite backends pickle values — only cache data your own
application produced.

```python
from spanstack_cache import Cache, SQLiteBackend

cache = Cache(SQLiteBackend("cache.sqlite3"), default_ttl=300)
user = cache.remember(f"user:{id}", 60, lambda: load_user(id), tags=("users",))
cache.tags(["users"]).flush()
```
