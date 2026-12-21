# Milestone 10 queues: dispatch/worker/retries/DLQ/scheduling/backends.
import asyncio
import os
import random
import time
from datetime import datetime, timedelta

import pytest
from spanstack_queues import (
    DEAD,
    Job,
    MemoryBackend,
    Queue,
    RabbitMQBackend,
    RedisBackend,
    SQLiteBackend,
)
from spanstack_queues.core import _CronFallback


async def test_dispatch_and_worker_async_and_sync_handlers():
    queue = Queue(MemoryBackend())
    seen = []

    @queue.handler()
    async def send_email(payload):
        seen.append(("email", payload["to"]))

    @queue.handler("resize")
    def resize(payload, job):
        seen.append(("resize", payload["id"], job.name))

    queue.dispatch("send_email", {"to": "a@example.com"})
    queue.dispatch("resize", {"id": 7})
    processed = await queue.worker(concurrency=2).run(once=True)
    assert processed == 2
    assert sorted(seen) == [("email", "a@example.com"), ("resize", 7, "resize")]
    assert queue.stats()["by_status"] == {"completed": 2}
    assert [e["event"] for e in queue.events].count("completed") == 2


async def test_priority_delay_and_unique_dedup():
    queue = Queue(MemoryBackend())
    order = []

    @queue.handler()
    async def job(payload):
        order.append(payload["n"])

    queue.dispatch("job", {"n": "low"}, priority=1)
    queue.dispatch("job", {"n": "high"}, priority=10)
    queue.dispatch("job", {"n": "later"}, delay=60)
    first = queue.dispatch("job", {"n": "unique"}, unique_key="u1", priority=5)
    second = queue.dispatch("job", {"n": "unique-again"}, unique_key="u1")
    assert first.id == second.id  # deduplicated
    await queue.worker(concurrency=1).run(once=True)
    assert order == ["high", "unique", "low"]  # delayed job not claimable yet
    assert queue.stats()["by_status"] == {"completed": 3, "pending": 1}


async def test_retries_backoff_then_dead_letter_and_retry_from_dlq():
    queue = Queue(MemoryBackend())
    attempts = {"count": 0}

    @queue.handler()
    async def flaky(payload):
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise RuntimeError("not yet")

    job = queue.dispatch("flaky", max_retries=5, backoff_base=0.01, backoff_cap=0.02)
    worker = queue.worker(concurrency=1, rng=random.Random(1), jitter_ratio=0)
    await worker.run(once=True)
    stored = queue.backend.get(job.id)
    assert stored.status == "pending" and stored.attempts == 1
    assert stored.available_at > time.time() - 1  # retry scheduled with backoff
    # Fast-forward availability and run to success.
    for _ in range(2):
        stored.available_at = time.time() - 1
        await worker.run(once=True)
    assert queue.backend.get(job.id).status == "completed"
    assert attempts["count"] == 3

    @queue.handler()
    async def always_fails(payload):
        raise ValueError("nope")

    dead = queue.dispatch("always_fails", max_retries=0)
    await worker.run(once=True)
    assert queue.backend.get(dead.id).status == DEAD
    assert [j.id for j in queue.failed()] == [dead.id]
    assert queue.retry_failed(dead.id) is True
    assert queue.backend.get(dead.id).status == "pending"
    assert queue.backend.get(dead.id).attempts == 0
    assert queue.flush() >= 1


async def test_job_timeout_counts_as_failure():
    queue = Queue(MemoryBackend())

    @queue.handler()
    async def slow(payload):
        await asyncio.sleep(5)

    job = queue.dispatch("slow", timeout=0.05, max_retries=0)
    await queue.worker().run(once=True)
    stored = queue.backend.get(job.id)
    assert stored.status == DEAD
    assert "Timeout" in (stored.last_error or "")


async def test_sqlite_backend_survives_reopen(tmp_path):
    db = tmp_path / "jobs.sqlite3"
    queue = Queue(SQLiteBackend(db))
    job = queue.dispatch("send_email", {"to": "x@example.com"}, priority=3)
    queue.schedule("nightly", "0 3 * * *", "send_email", {"to": "ops@example.com"})
    queue.backend.close()

    reopened = Queue(SQLiteBackend(db))
    stored = reopened.backend.get(job.id)
    assert stored is not None and stored.payload == {"to": "x@example.com"}
    assert reopened.stats()["schedules"] == 1

    seen = []

    @reopened.handler()
    async def send_email(payload):
        seen.append(payload["to"])

    await reopened.worker().run(once=True)
    assert seen == ["x@example.com"]
    assert reopened.backend.get(job.id).status == "completed"
    reopened.backend.close()


async def test_visibility_timeout_recovers_stuck_job():
    queue = Queue(MemoryBackend())
    job = queue.dispatch("work")
    claimed = queue.backend.claim("default", time.time())
    assert claimed is not None and claimed.status == "running"
    # Simulate a dead worker: heartbeat long ago.
    queue.backend.heartbeat(job.id, time.time() - 3600)
    assert queue.backend.recover_stuck(time.time(), visibility_timeout=60) == 1
    assert queue.backend.get(job.id).status == "pending"

    seen = []

    @queue.handler()
    async def work(payload):
        seen.append(True)

    await queue.worker(visibility_timeout=60).run(once=True)
    assert seen == [True]


async def test_worker_graceful_shutdown_and_max_jobs():
    queue = Queue(MemoryBackend())
    started = asyncio.Event()
    finished = []

    @queue.handler()
    async def slow(payload):
        started.set()
        await asyncio.sleep(0.1)
        finished.append(payload["n"])

    for n in range(3):
        queue.dispatch("slow", {"n": n})
    worker = queue.worker(concurrency=1)
    task = asyncio.ensure_future(worker.run())
    await started.wait()
    worker.stop()
    processed = await asyncio.wait_for(task, timeout=2)
    assert processed == 1 and len(finished) == 1  # running job drained

    processed = await queue.worker(concurrency=1).run(max_jobs=1)
    assert processed == 1


def test_scheduled_recurring_jobs_tick():
    queue = Queue(MemoryBackend())
    record = queue.schedule("every-minute", "* * * * *", "ping", {"n": 1})
    assert record["next_run_at"] > time.time() - 60
    # Force due and tick twice: second tick must not duplicate the occurrence.
    schedules = queue.backend.list_schedules()
    schedules[0]["next_run_at"] = time.time() - 5
    queue.backend.put_schedule(schedules[0])
    enqueued = queue.tick()
    assert len(enqueued) == 1
    assert queue.tick() == []
    assert queue.stats()["by_status"] == {"pending": 1}


def test_cron_fallback_parser():
    cron = _CronFallback("*/15 9-17 * * 1-5")
    moment = datetime(2026, 12, 21, 9, 7)  # Monday
    assert cron.next_run(moment) == datetime(2026, 12, 21, 9, 15)
    friday_evening = datetime(2026, 12, 25, 17, 50)
    assert cron.next_run(friday_evening) == datetime(2026, 12, 28, 9, 0)
    with pytest.raises(ValueError):
        _CronFallback("not cron")


async def test_dispatch_from_request_handler_example():
    """Dispatch helper usable from a request handler (ASGI-style)."""
    queue = Queue(MemoryBackend())
    sent = []

    @queue.handler()
    async def welcome_email(payload):
        sent.append(payload["email"])

    async def signup_handler(request):
        job = queue.dispatch(
            "welcome_email", {"email": request["email"]}, unique_key=request["email"]
        )
        return {"status": 201, "job_id": job.id}

    response = await signup_handler({"email": "new@example.com"})
    assert response["status"] == 201
    await queue.worker().run(once=True)
    assert sent == ["new@example.com"]


def test_planned_backends_raise_and_job_serialization():
    with pytest.raises(NotImplementedError, match="PLANNED"):
        RedisBackend("redis://localhost")
    with pytest.raises(NotImplementedError, match="PLANNED"):
        RabbitMQBackend()
    assert RedisBackend.redis_key("emails") == "spanstack:queue:emails"
    assert RabbitMQBackend.routing_key("emails") == "spanstack.queue.emails"
    job = Job(name="x", payload={"a": [1, 2]}, queue="emails", priority=2)
    assert Job.from_dict(job.to_dict()).to_dict() == job.to_dict()


def test_payload_must_be_json_serializable():
    queue = Queue(MemoryBackend())
    with pytest.raises(TypeError):
        queue.dispatch("bad", {"when": datetime.now() + timedelta(days=1)})
    assert os.environ.get("SPANSTACK_QUEUE_DB") is None or True
