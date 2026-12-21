# Milestone 10 cache: backends, tags, counters, stampede, HTTP middleware.
import asyncio
import threading
import time

import pytest
from spanstack_cache import (
    Cache,
    FileBackend,
    HttpCacheMiddleware,
    MemcachedBackend,
    MemoryBackend,
    NullBackend,
    QueryCache,
    RedisBackend,
    SQLiteBackend,
)


@pytest.mark.parametrize(
    "make_backend",
    [
        lambda tmp: MemoryBackend(maxsize=100),
        lambda tmp: FileBackend(tmp / "cache-files"),
        lambda tmp: SQLiteBackend(tmp / "cache.sqlite3"),
    ],
)
def test_backends_round_trip_ttl_tags_counters(tmp_path, make_backend):
    cache = Cache(make_backend(tmp_path), default_ttl=60)
    assert cache.get("missing", "fallback") == "fallback"
    assert not cache.has("missing")
    cache.set("user:1", {"name": "Salahuddin"}, tags=("users",))
    cache.set("user:2", {"name": "Other"}, tags=("users",))
    cache.set("config", {"debug": True})
    assert cache.get("user:1") == {"name": "Salahuddin"}
    assert cache.has("config")

    cache.set("short", "lived", ttl=0.05)
    time.sleep(0.07)
    assert cache.get("short") is None

    assert cache.increment("counter") == 1
    assert cache.increment("counter", 4) == 5
    assert cache.decrement("counter", 2) == 3

    assert cache.tags(["users"]).flush() == 2
    assert cache.get("user:1") is None
    assert cache.get("config") == {"debug": True}
    assert cache.delete("config") is True
    assert cache.delete("config") is False

    stats = cache.stats()
    assert stats.hits >= 2 and stats.misses >= 2 and stats.sets >= 4
    assert 0 < stats.hit_rate < 1
    cache.backend.close()


def test_memory_lru_eviction_and_null_backend():
    cache = Cache(MemoryBackend(maxsize=2))
    cache.set("a", 1)
    cache.set("b", 2)
    assert cache.get("a") == 1  # a becomes most-recent
    cache.set("c", 3)  # evicts b
    assert cache.get("b") is None
    assert cache.get("a") == 1 and cache.get("c") == 3
    assert cache.stats().evictions == 1

    null = Cache(NullBackend())
    null.set("x", 1)
    assert null.get("x") is None
    assert null.remember("x", 60, lambda: 42) == 42


def test_remember_stampede_protection():
    cache = Cache(MemoryBackend())
    calls = {"count": 0}
    barrier = threading.Barrier(8)

    def factory():
        calls["count"] += 1
        time.sleep(0.05)
        return "computed"

    results = []

    def worker():
        barrier.wait()
        results.append(cache.remember("hot", 60, factory))

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results == ["computed"] * 8
    assert calls["count"] == 1


async def test_remember_async_stampede():
    cache = Cache(MemoryBackend())
    calls = {"count": 0}

    async def factory():
        calls["count"] += 1
        await asyncio.sleep(0.05)
        return 7

    results = await asyncio.gather(*[cache.remember_async("k", 60, factory) for _ in range(6)])
    assert results == [7] * 6
    assert calls["count"] == 1


def test_stale_while_revalidate():
    cache = Cache(MemoryBackend())
    cache.set("page", "v1", ttl=0.05, stale_ttl=5)
    time.sleep(0.07)  # stale but not hard-expired
    assert cache.remember("page", 0.05, lambda: "v2", stale_ttl=5) == "v1"
    deadline = time.time() + 2
    while time.time() < deadline and cache.get("page") != "v2":
        time.sleep(0.02)
    assert cache.get("page") == "v2"
    assert cache.stats().stale_hits >= 1


def test_query_cache_hook_with_fake_orm():
    cache = Cache(MemoryBackend())
    query_cache = QueryCache(cache, ttl=60)
    executions = {"count": 0}

    class FakeORM:
        def fetch_users(self):
            executions["count"] += 1
            return [{"id": 1}]

    orm = FakeORM()
    first = query_cache.execute("users:all", orm.fetch_users, tags=("users",))
    second = query_cache.execute("users:all", orm.fetch_users, tags=("users",))
    assert first == second == [{"id": 1}]
    assert executions["count"] == 1
    assert query_cache.invalidate("users") == 1
    query_cache.execute("users:all", orm.fetch_users, tags=("users",))
    assert executions["count"] == 2


async def call_asgi(app, path="/", headers=None, method="GET"):
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "query_string": b"",
        "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()],
    }
    messages = []

    async def receive():
        return {"type": "http.request", "body": b""}

    async def send(message):
        messages.append(message)

    await app(scope, receive, send)
    status = next(m["status"] for m in messages if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    response_headers = {
        k.decode(): v.decode()
        for m in messages
        if m["type"] == "http.response.start"
        for k, v in m.get("headers", [])
    }
    return status, body, response_headers


async def test_http_cache_middleware_etag_and_hit():
    calls = {"count": 0}

    async def inner(scope, receive, send):
        calls["count"] += 1
        body = b'{"hello":"world"}'
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    app = HttpCacheMiddleware(inner, Cache(MemoryBackend()), ttl=60)
    status, body, headers = await call_asgi(app, "/hello")
    assert (status, headers["x-cache"]) == (200, "MISS")
    status, body2, headers = await call_asgi(app, "/hello")
    assert (status, headers["x-cache"], body2) == (200, "HIT", body)
    assert calls["count"] == 1
    etag = headers["etag"]
    status, body3, _ = await call_asgi(app, "/hello", headers={"if-none-match": etag})
    assert status == 304 and body3 == b""
    # POST is never cached.
    await call_asgi(app, "/hello", method="POST")
    assert calls["count"] == 2


async def test_http_cache_skips_private_responses():
    calls = {"count": 0}

    async def inner(scope, receive, send):
        calls["count"] += 1
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"cache-control", b"private"), (b"content-length", b"2")],
            }
        )
        await send({"type": "http.response.body", "body": b"ok"})

    app = HttpCacheMiddleware(inner, Cache(MemoryBackend()))
    await call_asgi(app, "/me")
    await call_asgi(app, "/me")
    assert calls["count"] == 2


def test_planned_backends_raise():
    with pytest.raises(NotImplementedError, match="PLANNED"):
        RedisBackend("redis://localhost")
    with pytest.raises(NotImplementedError, match="PLANNED"):
        MemcachedBackend()
    assert RedisBackend.redis_key("app", "k") == "app:k"
