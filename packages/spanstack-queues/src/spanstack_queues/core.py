# Spanstack Queues core: job model, handler registry, backends, worker,
# scheduler (Milestone 10).
#
# Backends: in-memory and SQLite (persistent across restarts) are fully
# implemented. Redis/RabbitMQ are PLANNED: the backend interface below is
# the contract they will implement; the stub classes raise
# NotImplementedError rather than pretending to work.
from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import random
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

PENDING = "pending"
RUNNING = "running"
COMPLETED = "completed"
DEAD = "dead"  # dead-letter queue


@dataclass
class Job:
    """A unit of background work. Payload must be JSON-serializable."""

    name: str
    payload: dict[str, Any] = field(default_factory=dict)
    queue: str = "default"
    priority: int = 0  # higher runs first
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    status: str = PENDING
    available_at: float = field(default_factory=time.time)  # delay / ETA
    created_at: float = field(default_factory=time.time)
    attempts: int = 0  # executions started
    max_retries: int = 3  # retries after the first attempt
    timeout: float | None = None  # per-attempt seconds
    unique_key: str | None = None  # dedup among pending/running jobs
    heartbeat_at: float | None = None
    last_error: str | None = None
    backoff_base: float = 1.0
    backoff_cap: float = 60.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Job:
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in known})

    def backoff_delay(self, rng: random.Random, jitter_ratio: float = 0.1) -> float:
        """Exponential backoff with jitter for the just-failed attempt."""
        delay = min(self.backoff_cap, self.backoff_base * (2 ** max(0, self.attempts - 1)))
        return delay + rng.uniform(0, jitter_ratio * delay)


class HandlerRegistry:
    """Maps job names to handler callables (sync or async).

    Handlers receive ``handler(payload)`` or ``handler(payload, job)``.
    """

    def __init__(self) -> None:
        self._handlers: dict[str, Callable[..., Any]] = {}

    def register(
        self, name: str | None = None
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
            self._handlers[name or func.__name__] = func
            return func

        return decorator

    def add(self, name: str, handler: Callable[..., Any]) -> None:
        self._handlers[name] = handler

    def get(self, name: str) -> Callable[..., Any] | None:
        return self._handlers.get(name)

    def names(self) -> list[str]:
        return sorted(self._handlers)


class QueueBackend(Protocol):
    """Storage contract. Redis/RabbitMQ backends (PLANNED) implement this."""

    def enqueue(self, job: Job) -> tuple[Job, bool]:
        """Store job; returns (job, created). Dedup by unique_key returns
        the existing pending/running job with created=False."""
        ...

    def claim(self, queue: str, now: float) -> Job | None:
        """Atomically take the next available job (priority, then FIFO)."""
        ...

    def complete(self, job_id: str) -> None: ...
    def fail(self, job_id: str, error: str, *, retry_at: float | None) -> None:
        """retry_at=None sends the job to the dead-letter queue."""
        ...

    def heartbeat(self, job_id: str, now: float) -> None: ...
    def recover_stuck(self, now: float, visibility_timeout: float) -> int:
        """Return running jobs with stale heartbeats to pending."""
        ...

    def get(self, job_id: str) -> Job | None: ...
    def list_jobs(self, queue: str | None = None, status: str | None = None) -> list[Job]: ...
    def retry_dead(self, job_id: str) -> bool: ...
    def flush(self, queue: str | None = None) -> int: ...
    def stats(self) -> dict[str, Any]: ...
    def put_schedule(self, schedule: dict[str, Any]) -> None: ...
    def list_schedules(self) -> list[dict[str, Any]]: ...
    def delete_schedule(self, name: str) -> bool: ...
    def close(self) -> None: ...


def _stats_from(jobs: list[Job]) -> dict[str, Any]:
    by_status: dict[str, int] = {}
    by_queue: dict[str, dict[str, int]] = {}
    for job in jobs:
        by_status[job.status] = by_status.get(job.status, 0) + 1
        queue_stats = by_queue.setdefault(job.queue, {})
        queue_stats[job.status] = queue_stats.get(job.status, 0) + 1
    return {"total": len(jobs), "by_status": by_status, "by_queue": by_queue}


class MemoryBackend:
    """In-process backend (tests, single-process apps)."""

    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._schedules: dict[str, dict[str, Any]] = {}
        self._lock = threading.RLock()

    def enqueue(self, job: Job) -> tuple[Job, bool]:
        json.dumps(job.payload)  # validate JSON-serializable early
        with self._lock:
            if job.unique_key:
                for existing in self._jobs.values():
                    if (
                        existing.unique_key == job.unique_key
                        and existing.queue == job.queue
                        and existing.status in (PENDING, RUNNING)
                    ):
                        return existing, False
            self._jobs[job.id] = job
            return job, True

    def claim(self, queue: str, now: float) -> Job | None:
        with self._lock:
            candidates = [
                job
                for job in self._jobs.values()
                if job.queue == queue and job.status == PENDING and job.available_at <= now
            ]
            if not candidates:
                return None
            candidates.sort(key=lambda j: (-j.priority, j.available_at, j.created_at))
            job = candidates[0]
            job.status = RUNNING
            job.attempts += 1
            job.heartbeat_at = now
            return job

    def complete(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job:
                job.status = COMPLETED
                job.last_error = None

    def fail(self, job_id: str, error: str, *, retry_at: float | None) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            job.last_error = error
            if retry_at is None:
                job.status = DEAD
            else:
                job.status = PENDING
                job.available_at = retry_at

    def heartbeat(self, job_id: str, now: float) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job:
                job.heartbeat_at = now

    def recover_stuck(self, now: float, visibility_timeout: float) -> int:
        recovered = 0
        with self._lock:
            for job in self._jobs.values():
                if job.status == RUNNING and (job.heartbeat_at or 0) < now - visibility_timeout:
                    job.status = PENDING
                    job.available_at = now
                    recovered += 1
        return recovered

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def list_jobs(self, queue: str | None = None, status: str | None = None) -> list[Job]:
        with self._lock:
            return [
                job
                for job in sorted(self._jobs.values(), key=lambda j: j.created_at)
                if (queue is None or job.queue == queue)
                and (status is None or job.status == status)
            ]

    def retry_dead(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or job.status != DEAD:
                return False
            job.status = PENDING
            job.attempts = 0
            job.available_at = time.time()
            return True

    def flush(self, queue: str | None = None) -> int:
        with self._lock:
            ids = [
                job_id for job_id, job in self._jobs.items() if queue is None or job.queue == queue
            ]
            for job_id in ids:
                del self._jobs[job_id]
            return len(ids)

    def stats(self) -> dict[str, Any]:
        return _stats_from(self.list_jobs())

    def put_schedule(self, schedule: dict[str, Any]) -> None:
        with self._lock:
            self._schedules[str(schedule["name"])] = dict(schedule)

    def list_schedules(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(s) for s in self._schedules.values()]

    def delete_schedule(self, name: str) -> bool:
        with self._lock:
            return self._schedules.pop(name, None) is not None

    def close(self) -> None:
        pass


_JOB_COLUMNS = (
    "id",
    "name",
    "payload",
    "queue",
    "priority",
    "status",
    "available_at",
    "created_at",
    "attempts",
    "max_retries",
    "timeout",
    "unique_key",
    "heartbeat_at",
    "last_error",
    "backoff_base",
    "backoff_cap",
)


class SQLiteBackend:
    """Persistent backend; jobs and schedules survive process restarts."""

    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS spanstack_jobs (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, payload TEXT NOT NULL,
                    queue TEXT NOT NULL, priority INTEGER NOT NULL, status TEXT NOT NULL,
                    available_at REAL NOT NULL, created_at REAL NOT NULL,
                    attempts INTEGER NOT NULL, max_retries INTEGER NOT NULL,
                    timeout REAL, unique_key TEXT, heartbeat_at REAL,
                    last_error TEXT, backoff_base REAL NOT NULL, backoff_cap REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS spanstack_jobs_claim
                    ON spanstack_jobs (queue, status, available_at);
                CREATE TABLE IF NOT EXISTS spanstack_schedules (
                    name TEXT PRIMARY KEY, data TEXT NOT NULL
                );
                """
            )
            self._conn.commit()

    def _row_to_job(self, row: sqlite3.Row) -> Job:
        data = dict(row)
        data["payload"] = json.loads(data["payload"])
        return Job.from_dict(data)

    def enqueue(self, job: Job) -> tuple[Job, bool]:
        payload = json.dumps(job.payload)
        with self._lock:
            if job.unique_key:
                row = self._conn.execute(
                    "SELECT * FROM spanstack_jobs WHERE unique_key=? AND queue=? "
                    "AND status IN (?,?) LIMIT 1",
                    (job.unique_key, job.queue, PENDING, RUNNING),
                ).fetchone()
                if row:
                    return self._row_to_job(row), False
            values = [payload if c == "payload" else getattr(job, c) for c in _JOB_COLUMNS]
            self._conn.execute(
                f"INSERT INTO spanstack_jobs ({','.join(_JOB_COLUMNS)}) "
                f"VALUES ({','.join('?' * len(_JOB_COLUMNS))})",
                values,
            )
            self._conn.commit()
            return job, True

    def claim(self, queue: str, now: float) -> Job | None:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute(
                    "SELECT * FROM spanstack_jobs WHERE queue=? AND status=? "
                    "AND available_at<=? ORDER BY priority DESC, available_at ASC, "
                    "created_at ASC LIMIT 1",
                    (queue, PENDING, now),
                ).fetchone()
                if row is None:
                    self._conn.commit()
                    return None
                self._conn.execute(
                    "UPDATE spanstack_jobs SET status=?, attempts=attempts+1, "
                    "heartbeat_at=? WHERE id=?",
                    (RUNNING, now, row["id"]),
                )
                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise
            job = self._row_to_job(row)
            job.status = RUNNING
            job.attempts += 1
            job.heartbeat_at = now
            return job

    def _update(self, sql: str, params: tuple[Any, ...]) -> int:
        with self._lock:
            cursor = self._conn.execute(sql, params)
            self._conn.commit()
            return cursor.rowcount

    def complete(self, job_id: str) -> None:
        self._update(
            "UPDATE spanstack_jobs SET status=?, last_error=NULL WHERE id=?",
            (COMPLETED, job_id),
        )

    def fail(self, job_id: str, error: str, *, retry_at: float | None) -> None:
        if retry_at is None:
            self._update(
                "UPDATE spanstack_jobs SET status=?, last_error=? WHERE id=?",
                (DEAD, error, job_id),
            )
        else:
            self._update(
                "UPDATE spanstack_jobs SET status=?, last_error=?, available_at=? WHERE id=?",
                (PENDING, error, retry_at, job_id),
            )

    def heartbeat(self, job_id: str, now: float) -> None:
        self._update("UPDATE spanstack_jobs SET heartbeat_at=? WHERE id=?", (now, job_id))

    def recover_stuck(self, now: float, visibility_timeout: float) -> int:
        return self._update(
            "UPDATE spanstack_jobs SET status=?, available_at=? WHERE status=? "
            "AND COALESCE(heartbeat_at,0) < ?",
            (PENDING, now, RUNNING, now - visibility_timeout),
        )

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM spanstack_jobs WHERE id=?", (job_id,)
            ).fetchone()
            return self._row_to_job(row) if row else None

    def list_jobs(self, queue: str | None = None, status: str | None = None) -> list[Job]:
        clauses, params = [], []
        if queue is not None:
            clauses.append("queue=?")
            params.append(queue)
        if status is not None:
            clauses.append("status=?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM spanstack_jobs {where} ORDER BY created_at ASC", params
            ).fetchall()
            return [self._row_to_job(row) for row in rows]

    def retry_dead(self, job_id: str) -> bool:
        return (
            self._update(
                "UPDATE spanstack_jobs SET status=?, attempts=0, available_at=? "
                "WHERE id=? AND status=?",
                (PENDING, time.time(), job_id, DEAD),
            )
            > 0
        )

    def flush(self, queue: str | None = None) -> int:
        if queue is None:
            return self._update("DELETE FROM spanstack_jobs", ())
        return self._update("DELETE FROM spanstack_jobs WHERE queue=?", (queue,))

    def stats(self) -> dict[str, Any]:
        return _stats_from(self.list_jobs())

    def put_schedule(self, schedule: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO spanstack_schedules (name, data) VALUES (?,?) "
                "ON CONFLICT(name) DO UPDATE SET data=excluded.data",
                (str(schedule["name"]), json.dumps(schedule)),
            )
            self._conn.commit()

    def list_schedules(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT data FROM spanstack_schedules").fetchall()
            return [json.loads(row["data"]) for row in rows]

    def delete_schedule(self, name: str) -> bool:
        return self._update("DELETE FROM spanstack_schedules WHERE name=?", (name,)) > 0

    def close(self) -> None:
        with self._lock:
            self._conn.close()


class _PlannedBackend:
    """PLANNED backend stub: interface defined, transport not implemented."""

    planned = True
    transport = "planned"

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        raise NotImplementedError(
            f"{type(self).__name__} is PLANNED, not implemented in this milestone. "
            "Use MemoryBackend or SQLiteBackend; the QueueBackend protocol is the "
            "contract a future transport will implement."
        )


class RedisBackend(_PlannedBackend):
    """PLANNED: Redis lists/sorted-sets transport (not implemented)."""

    transport = "redis"

    @staticmethod
    def redis_key(queue: str) -> str:
        """Key naming a future Redis backend will use (mapping contract)."""
        return f"spanstack:queue:{queue}"


class RabbitMQBackend(_PlannedBackend):
    """PLANNED: RabbitMQ/AMQP transport (not implemented)."""

    transport = "rabbitmq"

    @staticmethod
    def routing_key(queue: str) -> str:
        return f"spanstack.queue.{queue}"


# -- Cron (reuse spanstack-data when importable; built-in fallback) --------------


class _CronFallback:
    """Minimal 5-field cron with the same semantics as spanstack-data's parser.

    Used only when spanstack-data is not installed, so spanstack-queues keeps
    zero hard dependencies.
    """

    def __init__(self, expression: str) -> None:
        fields = expression.split()
        if len(fields) != 5:
            raise ValueError("cron expression must have 5 fields: minute hour dom month dow")
        self.expression = expression
        self.minutes = self._field(fields[0], 0, 59)
        self.hours = self._field(fields[1], 0, 23)
        self.dom = self._field(fields[2], 1, 31)
        self.months = self._field(fields[3], 1, 12)
        dow = self._field(fields[4], 0, 7)
        self.dow = frozenset(0 if d == 7 else d for d in dow)
        self.dom_restricted = fields[2] != "*"
        self.dow_restricted = fields[4] != "*"

    @staticmethod
    def _field(text: str, low: int, high: int) -> frozenset[int]:
        values: set[int] = set()
        for part in text.split(","):
            step = 1
            if "/" in part:
                part, step_text = part.split("/", 1)
                step = int(step_text)
                if step < 1:
                    raise ValueError("invalid cron step")
            if part == "*":
                start, end = low, high
            elif "-" in part:
                start_text, end_text = part.split("-", 1)
                start, end = int(start_text), int(end_text)
            else:
                start = end = int(part)
            if start < low or end > high or start > end:
                raise ValueError(f"cron value out of range: {part!r}")
            values.update(range(start, end + 1, step))
        return frozenset(values)

    def _day_matches(self, moment: datetime) -> bool:
        dom_match = moment.day in self.dom
        dow_match = (moment.weekday() + 1) % 7 in self.dow
        if self.dom_restricted and self.dow_restricted:
            return dom_match or dow_match
        if self.dom_restricted:
            return dom_match
        if self.dow_restricted:
            return dow_match
        return True

    def next_run(self, after: datetime | None = None) -> datetime:
        start = (after or datetime.now()).replace(second=0, microsecond=0) + timedelta(minutes=1)
        candidate = start
        for _ in range(366 * 5):
            day_start = candidate.replace(hour=0, minute=0)
            probe = day_start.replace(hour=12)
            if probe.month in self.months and self._day_matches(probe):
                for hour in sorted(self.hours):
                    for minute in sorted(self.minutes):
                        moment = day_start.replace(hour=hour, minute=minute)
                        if moment >= start:
                            return moment
            candidate = day_start + timedelta(days=1)
        raise ValueError(f"cron expression {self.expression!r} never fires within 5 years")


def parse_cron(expression: str) -> Any:
    """Parse cron via spanstack-data when available, else the built-in parser."""
    try:
        from spanstack_data import parse_cron as _parse

        return _parse(expression)
    except ImportError:
        return _CronFallback(expression)


# -- Queue facade --------------------------------------------------------------


class Queue:
    """Dispatch jobs, schedule recurring jobs, inspect/repair the queue."""

    def __init__(
        self,
        backend: QueueBackend | None = None,
        registry: HandlerRegistry | None = None,
        *,
        default_queue: str = "default",
        on_event: Callable[[dict[str, Any]], Any] | None = None,
    ) -> None:
        self.backend: QueueBackend = backend or MemoryBackend()  # type: ignore[assignment]
        self.registry = registry or HandlerRegistry()
        self.default_queue = default_queue
        self.on_event = on_event
        self.events: list[dict[str, Any]] = []

    def emit(self, event: str, job: Job | None = None, **detail: Any) -> None:
        record = {
            "event": event,
            "job_id": job.id if job else None,
            "name": job.name if job else None,
            "queue": job.queue if job else None,
            "at": time.time(),
            **detail,
        }
        self.events.append(record)
        if self.on_event is not None:
            with contextlib.suppress(Exception):
                self.on_event(record)

    def handler(
        self, name: str | None = None
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        return self.registry.register(name)

    def dispatch(
        self,
        name: str,
        payload: dict[str, Any] | None = None,
        *,
        queue: str | None = None,
        priority: int = 0,
        delay: float | None = None,
        eta: float | datetime | None = None,
        max_retries: int = 3,
        timeout: float | None = None,
        unique_key: str | None = None,
        backoff_base: float = 1.0,
        backoff_cap: float = 60.0,
    ) -> Job:
        """Enqueue a job. With ``unique_key``, an existing pending/running
        job with the same key+queue is returned instead of a duplicate."""
        if eta is not None:
            available = eta.timestamp() if isinstance(eta, datetime) else float(eta)
        elif delay is not None:
            available = time.time() + delay
        else:
            available = time.time()
        job = Job(
            name=name,
            payload=dict(payload or {}),
            queue=queue or self.default_queue,
            priority=priority,
            available_at=available,
            max_retries=max_retries,
            timeout=timeout,
            unique_key=unique_key,
            backoff_base=backoff_base,
            backoff_cap=backoff_cap,
        )
        stored, created = self.backend.enqueue(job)
        self.emit("dispatched" if created else "deduplicated", stored)
        return stored

    def schedule(
        self,
        name: str,
        cron: str,
        job_name: str,
        payload: dict[str, Any] | None = None,
        *,
        queue: str | None = None,
        priority: int = 0,
        max_retries: int = 3,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Register a recurring job (5-field cron). Persisted in backend."""
        parsed = parse_cron(cron)
        record = {
            "name": name,
            "cron": cron,
            "job_name": job_name,
            "payload": dict(payload or {}),
            "queue": queue or self.default_queue,
            "priority": priority,
            "max_retries": max_retries,
            "timeout": timeout,
            "next_run_at": parsed.next_run(datetime.now()).timestamp(),
        }
        self.backend.put_schedule(record)
        return record

    def tick(self, now: float | None = None) -> list[Job]:
        """Enqueue due recurring jobs (call periodically / from the worker)."""
        moment = now if now is not None else time.time()
        enqueued: list[Job] = []
        for record in self.backend.list_schedules():
            if record["next_run_at"] > moment:
                continue
            due_at = record["next_run_at"]
            job = self.dispatch(
                record["job_name"],
                record.get("payload") or {},
                queue=record.get("queue"),
                priority=record.get("priority", 0),
                max_retries=record.get("max_retries", 3),
                timeout=record.get("timeout"),
                unique_key=f"schedule:{record['name']}:{int(due_at)}",
            )
            enqueued.append(job)
            parsed = parse_cron(record["cron"])
            next_run = parsed.next_run(datetime.fromtimestamp(due_at))
            while next_run.timestamp() <= moment:  # skip missed occurrences
                next_run = parsed.next_run(next_run)
            record["next_run_at"] = next_run.timestamp()
            self.backend.put_schedule(record)
            self.emit("scheduled", job, schedule=record["name"])
        return enqueued

    def stats(self) -> dict[str, Any]:
        stats = self.backend.stats()
        stats["schedules"] = len(self.backend.list_schedules())
        stats["handlers"] = self.registry.names()
        return stats

    def failed(self, queue: str | None = None) -> list[Job]:
        return self.backend.list_jobs(queue=queue, status=DEAD)

    def retry_failed(self, job_id: str) -> bool:
        ok = self.backend.retry_dead(job_id)
        if ok:
            self.emit("retried_from_dlq", self.backend.get(job_id))
        return ok

    def flush(self, queue: str | None = None) -> int:
        return self.backend.flush(queue)

    def worker(self, **options: Any) -> QueueWorker:
        return QueueWorker(self, **options)


# -- Worker --------------------------------------------------------------------


class QueueWorker:
    """Async worker loop with concurrency limit and graceful shutdown."""

    def __init__(
        self,
        queue: Queue,
        *,
        queues: list[str] | None = None,
        concurrency: int = 4,
        poll_interval: float = 0.05,
        visibility_timeout: float = 60.0,
        heartbeat_interval: float = 10.0,
        jitter_ratio: float = 0.1,
        rng: random.Random | None = None,
        scheduler_tick: bool = True,
    ) -> None:
        self.queue = queue
        self.queues = queues or [queue.default_queue]
        self.concurrency = max(1, concurrency)
        self.poll_interval = poll_interval
        self.visibility_timeout = visibility_timeout
        self.heartbeat_interval = heartbeat_interval
        self.jitter_ratio = jitter_ratio
        self.rng = rng or random.Random()
        self.scheduler_tick = scheduler_tick
        self._stop = asyncio.Event()
        self.processed = 0

    def stop(self) -> None:
        """Request graceful shutdown: finish running jobs, claim no new ones."""
        self._stop.set()

    async def _execute(self, job: Job) -> None:
        handler = self.queue.registry.get(job.name)
        heartbeat = asyncio.ensure_future(self._heartbeat(job))
        try:
            if handler is None:
                raise LookupError(f"no handler registered for job {job.name!r}")
            params = inspect.signature(handler).parameters
            positional = [
                p
                for p in params.values()
                if p.kind
                in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
            ]
            args: tuple[Any, ...] = (job.payload, job) if len(positional) >= 2 else (job.payload,)
            if inspect.iscoroutinefunction(handler):
                awaitable = handler(*args)
            else:
                awaitable = asyncio.to_thread(handler, *args)
            if job.timeout is not None:
                await asyncio.wait_for(awaitable, timeout=job.timeout)
            else:
                await awaitable
        except asyncio.CancelledError:
            self.queue.backend.fail(job.id, "cancelled", retry_at=time.time())
            raise
        except BaseException as exc:  # noqa: BLE001 - job boundary
            error = f"{type(exc).__name__}: {exc}"
            if job.attempts <= job.max_retries:
                retry_at = time.time() + job.backoff_delay(self.rng, self.jitter_ratio)
                self.queue.backend.fail(job.id, error, retry_at=retry_at)
                self.queue.emit("retry_scheduled", job, error=error, retry_at=retry_at)
            else:
                self.queue.backend.fail(job.id, error, retry_at=None)
                self.queue.emit("dead_lettered", job, error=error)
        else:
            self.queue.backend.complete(job.id)
            self.queue.emit("completed", job)
        finally:
            heartbeat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await heartbeat
            self.processed += 1

    async def _heartbeat(self, job: Job) -> None:
        while True:
            await asyncio.sleep(self.heartbeat_interval)
            self.queue.backend.heartbeat(job.id, time.time())

    def _claim_next(self) -> Job | None:
        now = time.time()
        for queue_name in self.queues:
            job = self.queue.backend.claim(queue_name, now)
            if job is not None:
                self.queue.emit("claimed", job, attempt=job.attempts)
                return job
        return None

    async def run(self, *, max_jobs: int | None = None, once: bool = False) -> int:
        """Run until stopped, ``max_jobs`` processed, or (``once``) drained.

        ``once`` still waits for delayed/retry jobs already claimed... no:
        it exits when nothing is claimable and nothing is running, which
        makes it suitable for cron-style invocations and tests.
        Returns the number of jobs processed in this run.
        """
        self._stop.clear()
        self.queue.backend.recover_stuck(time.time(), self.visibility_timeout)
        running: set[asyncio.Task[None]] = set()
        started = self.processed
        last_tick = 0.0
        try:
            while not self._stop.is_set():
                if max_jobs is not None and self.processed - started >= max_jobs:
                    break
                if self.scheduler_tick and time.monotonic() - last_tick > 1.0:
                    self.queue.tick()
                    last_tick = time.monotonic()
                done = {task for task in running if task.done()}
                for task in done:
                    running.discard(task)
                    with contextlib.suppress(asyncio.CancelledError):
                        task.exception()  # already handled in _execute
                claimed_any = False
                while len(running) < self.concurrency and not self._stop.is_set():
                    if (
                        max_jobs is not None
                        and (self.processed - started) + len(running) >= max_jobs
                    ):
                        break
                    job = self._claim_next()
                    if job is None:
                        break
                    claimed_any = True
                    running.add(asyncio.ensure_future(self._execute(job)))
                if once and not running and not claimed_any:
                    break
                if not running and not claimed_any:
                    with contextlib.suppress(asyncio.TimeoutError):
                        await asyncio.wait_for(self._stop.wait(), timeout=self.poll_interval)
                elif running:
                    await asyncio.wait(running, timeout=self.poll_interval)
        finally:
            if running:
                await asyncio.gather(*running, return_exceptions=True)
        return self.processed - started

    def run_sync(self, *, max_jobs: int | None = None, once: bool = False) -> int:
        return asyncio.run(self.run(max_jobs=max_jobs, once=once))
