# Spanstack Queues (Milestone 10): background jobs with retries, priorities,
# delays, dedup, dead-letter queue, scheduling and async workers.
#
#   queue = Queue(SQLiteBackend("jobs.sqlite3"))
#   @queue.handler()
#   async def send_email(payload): ...
#   queue.dispatch("send_email", {"to": "a@example.com"}, delay=60)
#   await queue.worker(concurrency=4).run()
#
# Redis/RabbitMQ transports are PLANNED (stubs raise NotImplementedError).
from spanstack_queues.core import (
    COMPLETED,
    DEAD,
    PENDING,
    RUNNING,
    HandlerRegistry,
    Job,
    MemoryBackend,
    Queue,
    QueueBackend,
    QueueWorker,
    RabbitMQBackend,
    RedisBackend,
    SQLiteBackend,
    parse_cron,
)

__version__ = "0.20.0-alpha"

__all__ = [
    "COMPLETED",
    "DEAD",
    "PENDING",
    "RUNNING",
    "HandlerRegistry",
    "Job",
    "MemoryBackend",
    "Queue",
    "QueueBackend",
    "QueueWorker",
    "RabbitMQBackend",
    "RedisBackend",
    "SQLiteBackend",
    "__version__",
    "parse_cron",
]
