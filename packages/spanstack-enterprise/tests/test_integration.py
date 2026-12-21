# Cross-package integration: two stateless instances sharing SQLite
# cache + queue (scaling proof), tenant-tagged jobs, audit + admin.
from __future__ import annotations

from spanstack_cache import Cache
from spanstack_cache.core import SQLiteBackend as CacheSQLiteBackend
from spanstack_enterprise import DistributedRateLimiter, tag_job, validate_scaling_config
from spanstack_queues import Queue
from spanstack_queues.core import SQLiteBackend as QueueSQLiteBackend


def test_two_instances_share_cache_and_rate_limit(tmp_path):
    db = tmp_path / "cache.sqlite3"
    instance_a = Cache(CacheSQLiteBackend(db))
    instance_b = Cache(CacheSQLiteBackend(db))
    instance_a.set("session:ada", {"user": "ada"}, ttl=300)
    assert instance_b.get("session:ada") == {"user": "ada"}  # no sticky session needed

    limiter_a = DistributedRateLimiter(instance_a, limit=2, window_seconds=60)
    limiter_b = DistributedRateLimiter(instance_b, limit=2, window_seconds=60)
    assert limiter_a.allow("acme", now=1000.0)[0] is True
    assert limiter_b.allow("acme", now=1000.0)[0] is True
    assert limiter_a.allow("acme", now=1000.0)[0] is False  # shared counter


async def test_two_instances_share_queue_with_tenant_tag(tmp_path):
    db = tmp_path / "jobs.sqlite3"
    producer = Queue(QueueSQLiteBackend(db))
    consumer = Queue(QueueSQLiteBackend(db))
    seen = []

    @consumer.handler()
    async def send_email(payload):
        seen.append(payload)

    producer.dispatch("send_email", tag_job({"to": "ada@acme.example"}, "acme"))
    await consumer.worker().run(once=True)
    assert seen and seen[0]["to"] == "ada@acme.example"
    assert seen[0].get("tenant") == "acme" or seen[0].get("_tenant") == "acme"


def test_scaling_config_flags_local_backends():
    issues = validate_scaling_config(
        {"workers": 4, "cache_backend": "memory", "queue_backend": "memory", "debug": True}
    )
    text = " ".join(issues)
    assert "cache" in text and "queue" in text
    ok = validate_scaling_config(
        {
            "workers": 4,
            "cache_backend": "sqlite",
            "queue_backend": "sqlite",
            "session_backend": "cache",
            "secret_key": "set-from-env",
            "debug": False,
            "env": "production",
        }
    )
    assert not any(i.startswith("[error]") for i in ok)
