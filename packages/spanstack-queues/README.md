# spanstack-queues

Background jobs for Spanstack (Milestone 10). Stdlib-only.

- Job model: name, JSON payload, queue, priority, delay/ETA, retries with
  exponential backoff + jitter, per-attempt timeout, `unique_key` dedup.
- Handler registry via `@queue.handler()` (sync or async handlers;
  `handler(payload)` or `handler(payload, job)`).
- Backends: `MemoryBackend`, `SQLiteBackend` (persistent across restarts).
  Redis/RabbitMQ are **PLANNED** — stubs raise `NotImplementedError`; the
  `QueueBackend` protocol is the contract.
- Worker: concurrency limit, graceful shutdown, heartbeat +
  visibility-timeout recovery of stuck jobs, dead-letter queue with
  retry-from-DLQ, stats/events.
- Recurring jobs: 5-field cron (reuses `spanstack-data`'s parser when
  installed, built-in fallback otherwise; no hard dependency).
- CLI: `spanstack queue work|stats|failed|retry|flush` (see spanstack-cli).
- Spanstack language: `import spanstack.queue` (dispatch/stats bridge).

```python
from spanstack_queues import Queue, SQLiteBackend

queue = Queue(SQLiteBackend("jobs.sqlite3"))


@queue.handler()
async def send_email(payload): ...


queue.dispatch("send_email", {"to": "a@example.com"}, delay=60, priority=5)
queue.schedule("nightly", "0 3 * * *", "send_email", {"to": "ops@example.com"})
await queue.worker(concurrency=4).run()
```
