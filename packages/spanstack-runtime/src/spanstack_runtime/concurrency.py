# Async concurrency utilities (Milestone 10): structured concurrency,
# timeouts, channels, rate limiting, pools, background tasks, loop-lag
# monitoring and sync<->async bridges. Stdlib asyncio only.
from __future__ import annotations

import asyncio
import contextlib
import threading
import time
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from pathlib import Path
from types import TracebackType
from typing import Any, Generic, TypeVar

T = TypeVar("T")


class SpanstackTimeoutError(TimeoutError):
    """Raised by :func:`timeout_scope` when its deadline expires."""


class TaskGroupError(Exception):
    """One or more tasks in a :class:`StructuredTaskGroup` failed.

    ``exceptions`` holds every failure (not just the first), in completion
    order. Cancellation of the group itself is never wrapped in this type.
    """

    def __init__(self, exceptions: list[BaseException]) -> None:
        self.exceptions = exceptions
        summary = "; ".join(f"{type(exc).__name__}: {exc}" for exc in exceptions)
        super().__init__(f"{len(exceptions)} task(s) failed: {summary}")


class StructuredTaskGroup:
    """Structured concurrency on top of ``asyncio.TaskGroup``.

    Children are cancelled when the body raises or a sibling fails; all
    failures are collected into :class:`TaskGroupError` instead of an
    ``ExceptionGroup``. ``create_task`` returns the task; ``results()``
    returns child results in creation order after a clean exit.
    """

    def __init__(self, name: str | None = None) -> None:
        self.name = name
        self._group: asyncio.TaskGroup | None = None
        self._tasks: list[asyncio.Task[Any]] = []

    async def __aenter__(self) -> StructuredTaskGroup:
        self._group = asyncio.TaskGroup()
        await self._group.__aenter__()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> bool:
        assert self._group is not None
        try:
            await self._group.__aexit__(exc_type, exc, tb)
        except BaseExceptionGroup as group:  # noqa: F821 - py311 builtin
            failures = [e for e in group.exceptions if not isinstance(e, asyncio.CancelledError)]
            if exc is not None and failures == [exc]:
                raise exc from None
            if failures:
                raise TaskGroupError(failures) from group
            raise
        return False

    def create_task(
        self, coro: Coroutine[Any, Any, T], *, name: str | None = None
    ) -> asyncio.Task[T]:
        if self._group is None:
            raise RuntimeError("StructuredTaskGroup used outside 'async with'")
        task = self._group.create_task(coro, name=name)
        self._tasks.append(task)
        return task

    @property
    def tasks(self) -> list[asyncio.Task[Any]]:
        return list(self._tasks)

    def results(self) -> list[Any]:
        return [task.result() for task in self._tasks]


@contextlib.asynccontextmanager
async def timeout_scope(seconds: float | None) -> AsyncIterator[None]:
    """Cancel the body after ``seconds``; expiry raises SpanstackTimeoutError.

    ``None`` disables the deadline. Cancellation arriving from outside is
    propagated as ``CancelledError``, never converted to a timeout.
    """
    if seconds is None:
        yield
        return
    try:
        async with asyncio.timeout(seconds):
            yield
    except TimeoutError as exc:
        raise SpanstackTimeoutError(f"operation timed out after {seconds}s") from exc


async def shielded(awaitable: Awaitable[T]) -> T:
    """Await ``awaitable`` protected from outer cancellation.

    If the caller is cancelled, the inner work keeps running to completion
    in the background and ``CancelledError`` still propagates to the caller
    immediately (standard ``asyncio.shield`` semantics, named for clarity).
    """
    return await asyncio.shield(awaitable)


class QueueClosed(Exception):
    """Raised when putting to / getting from a closed :class:`Channel`."""


class Channel(Generic[T]):
    """Bounded async channel with explicit close semantics.

    ``maxsize=0`` means unbounded. After :meth:`close`, puts fail with
    :class:`QueueClosed`; gets drain remaining items, then raise
    ``QueueClosed`` (async iteration simply ends).
    """

    def __init__(self, maxsize: int = 0) -> None:
        self._queue: asyncio.Queue[T] = asyncio.Queue(maxsize=maxsize)
        self._closed = False
        self._close_event: asyncio.Event | None = None

    @property
    def closed(self) -> bool:
        return self._closed

    def qsize(self) -> int:
        return self._queue.qsize()

    def empty(self) -> bool:
        return self._queue.empty()

    def full(self) -> bool:
        return self._queue.full()

    async def put(self, item: T) -> None:
        if self._closed:
            raise QueueClosed("put on closed channel")
        if self._close_event is None:
            self._close_event = asyncio.Event()
        putter = asyncio.ensure_future(self._queue.put(item))
        closer = asyncio.ensure_future(self._close_event.wait())
        try:
            done, _pending = await asyncio.wait(
                {putter, closer}, return_when=asyncio.FIRST_COMPLETED
            )
            if putter in done:
                putter.result()
                return
            raise QueueClosed("channel closed while putting")
        finally:
            putter.cancel()
            closer.cancel()

    def put_nowait(self, item: T) -> None:
        if self._closed:
            raise QueueClosed("put on closed channel")
        self._queue.put_nowait(item)

    async def get(self) -> T:
        if self._closed and self._queue.empty():
            raise QueueClosed("get on closed, drained channel")
        if self._close_event is None:
            self._close_event = asyncio.Event()
            if self._closed:
                self._close_event.set()
        getter = asyncio.ensure_future(self._queue.get())
        closer = asyncio.ensure_future(self._close_event.wait())
        try:
            done, _pending = await asyncio.wait(
                {getter, closer}, return_when=asyncio.FIRST_COMPLETED
            )
            if getter in done:
                return getter.result()
            if not self._queue.empty():
                return self._queue.get_nowait()
            raise QueueClosed("get on closed, drained channel")
        finally:
            getter.cancel()
            closer.cancel()

    def get_nowait(self) -> T:
        try:
            return self._queue.get_nowait()
        except asyncio.QueueEmpty:
            if self._closed:
                raise QueueClosed("get on closed, drained channel") from None
            raise

    def close(self) -> None:
        self._closed = True
        if self._close_event is not None:
            self._close_event.set()

    def task_done(self) -> None:
        self._queue.task_done()

    async def join(self) -> None:
        await self._queue.join()

    def __aiter__(self) -> AsyncIterator[T]:
        return self._iterate()

    async def _iterate(self) -> AsyncIterator[T]:
        while True:
            try:
                yield await self.get()
            except QueueClosed:
                return


class AsyncSemaphore:
    """Semaphore with timed acquire (asyncio.Semaphore has none)."""

    def __init__(self, value: int = 1) -> None:
        if value < 1:
            raise ValueError("semaphore value must be >= 1")
        self._sem = asyncio.Semaphore(value)
        self._value = value

    @property
    def available(self) -> int:
        return int(getattr(self._sem, "_value", 0))  # no public accessor in asyncio

    async def acquire(self, timeout: float | None = None) -> bool:
        try:
            async with timeout_scope(timeout):
                await self._sem.acquire()
            return True
        except SpanstackTimeoutError:
            return False

    def release(self) -> None:
        self._sem.release()

    async def __aenter__(self) -> AsyncSemaphore:
        await self._sem.acquire()
        return self

    async def __aexit__(self, *exc: Any) -> None:
        self.release()


class AsyncRateLimiter:
    """Token-bucket rate limiter: ``rate`` tokens/sec, ``burst`` capacity."""

    def __init__(self, rate: float, burst: int | None = None) -> None:
        if rate <= 0:
            raise ValueError("rate must be > 0")
        self.rate = rate
        self.burst = burst if burst is not None else max(1, int(rate))
        self._tokens = float(self.burst)
        self._updated = time.monotonic()
        self._lock = asyncio.Lock()

    def _refill(self) -> None:
        now = time.monotonic()
        self._tokens = min(float(self.burst), self._tokens + (now - self._updated) * self.rate)
        self._updated = now

    async def try_acquire(self, tokens: int = 1) -> bool:
        async with self._lock:
            self._refill()
            if self._tokens >= tokens:
                self._tokens -= tokens
                return True
            return False

    async def acquire(self, tokens: int = 1, timeout: float | None = None) -> bool:
        """Wait for ``tokens``; returns False only on timeout."""
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            async with self._lock:
                self._refill()
                if self._tokens >= tokens:
                    self._tokens -= tokens
                    return True
                wait = (tokens - self._tokens) / self.rate
            if deadline is not None and time.monotonic() + wait > deadline:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                await asyncio.sleep(remaining)
                return await self.try_acquire(tokens)
            await asyncio.sleep(min(wait, 0.05))


class AsyncPool(Generic[T]):
    """Generic async object pool (connections, clients, ...).

    ``factory`` is a sync or async callable creating a resource;
    ``validate`` (optional, sync/async) returning False discards a pooled
    resource; ``close`` (optional) disposes resources on pool close or
    discard. ``acquire()`` is an async context manager.
    """

    def __init__(
        self,
        factory: Callable[[], T | Awaitable[T]],
        *,
        max_size: int = 10,
        validate: Callable[[T], bool | Awaitable[bool]] | None = None,
        close: Callable[[T], Any] | None = None,
        acquire_timeout: float | None = None,
    ) -> None:
        if max_size < 1:
            raise ValueError("max_size must be >= 1")
        self._factory = factory
        self.max_size = max_size
        self._validate = validate
        self._close_hook = close
        self.acquire_timeout = acquire_timeout
        self._idle: deque[T] = deque()
        self._size = 0
        self._cond = asyncio.Condition()
        self._closed = False
        self.created = 0
        self.discarded = 0

    @property
    def size(self) -> int:
        return self._size

    @property
    def idle(self) -> int:
        return len(self._idle)

    async def _maybe_await(self, value: Any) -> Any:
        if asyncio.iscoroutine(value) or isinstance(value, Awaitable):
            return await value
        return value

    async def _create(self) -> T:
        self._size += 1
        try:
            resource = await self._maybe_await(self._factory())
        except BaseException:
            self._size -= 1
            raise
        self.created += 1
        return resource  # type: ignore[return-value]

    async def _dispose(self, resource: T) -> None:
        self._size -= 1
        self.discarded += 1
        if self._close_hook is not None:
            with contextlib.suppress(Exception):
                await self._maybe_await(self._close_hook(resource))

    async def _checkout(self, timeout: float | None) -> T:
        deadline = None if timeout is None else time.monotonic() + timeout
        async with self._cond:
            while True:
                if self._closed:
                    raise RuntimeError("pool is closed")
                while self._idle:
                    resource = self._idle.popleft()
                    if self._validate is None or await self._maybe_await(self._validate(resource)):
                        return resource
                    await self._dispose(resource)
                if self._size < self.max_size:
                    return await self._create()
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    raise SpanstackTimeoutError("timed out waiting for a pooled resource")
                try:
                    async with timeout_scope(remaining):
                        await self._cond.wait()
                except SpanstackTimeoutError:
                    raise SpanstackTimeoutError("timed out waiting for a pooled resource") from None

    async def _checkin(self, resource: T, *, discard: bool = False) -> None:
        async with self._cond:
            if discard or self._closed:
                await self._dispose(resource)
            else:
                self._idle.append(resource)
            self._cond.notify()

    @contextlib.asynccontextmanager
    async def acquire(self, timeout: float | None = None) -> AsyncIterator[T]:
        resource = await self._checkout(self.acquire_timeout if timeout is None else timeout)
        try:
            yield resource
        except BaseException:
            await self._checkin(resource, discard=True)
            raise
        else:
            await self._checkin(resource)

    async def close(self) -> None:
        async with self._cond:
            self._closed = True
            idle = list(self._idle)
            self._idle.clear()
            self._cond.notify_all()
        for resource in idle:
            await self._dispose(resource)


class BackgroundTaskRegistry:
    """Owns fire-and-forget tasks: spawn, error collection, drained shutdown.

    Integrates with the core Application lifecycle via :meth:`attach_to_app`
    (duck-typed: anything with ``on_shutdown``).
    """

    def __init__(self, name: str = "background") -> None:
        self.name = name
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self.errors: list[tuple[str, BaseException]] = []
        self._counter = 0

    def spawn(
        self, coro: Coroutine[Any, Any, Any], *, name: str | None = None
    ) -> asyncio.Task[Any]:
        self._counter += 1
        task_name = name or f"{self.name}-{self._counter}"
        task = asyncio.ensure_future(coro)
        self._tasks[task_name] = task

        def _done(done_task: asyncio.Task[Any], _name: str = task_name) -> None:
            self._tasks.pop(_name, None)
            if not done_task.cancelled() and done_task.exception() is not None:
                exc = done_task.exception()
                assert exc is not None
                self.errors.append((_name, exc))

        task.add_done_callback(_done)
        return task

    @property
    def pending(self) -> list[str]:
        return [name for name, task in self._tasks.items() if not task.done()]

    async def drain(self, timeout: float | None = 10.0) -> list[tuple[str, BaseException]]:
        """Wait for pending tasks up to ``timeout``; cancel stragglers.

        Returns (and clears) the collected ``(name, exception)`` errors.
        """
        tasks = [task for task in self._tasks.values() if not task.done()]
        if tasks:
            try:
                async with timeout_scope(timeout):
                    await asyncio.gather(*tasks, return_exceptions=True)
            except SpanstackTimeoutError:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        errors, self.errors = self.errors, []
        return errors

    async def cancel_all(self) -> None:
        tasks = [task for task in self._tasks.values() if not task.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def attach_to_app(self, app: Any, *, timeout: float | None = 10.0) -> None:
        """Drain on application shutdown (core Application lifecycle)."""

        async def _drain() -> None:
            await self.drain(timeout=timeout)

        app.on_shutdown(_drain)


async def read_file(path: str | Path) -> bytes:
    return await asyncio.to_thread(Path(path).read_bytes)


async def write_file(path: str | Path, data: bytes | str) -> int:
    raw = data.encode("utf-8") if isinstance(data, str) else data

    def _write() -> int:
        Path(path).write_bytes(raw)
        return len(raw)

    return await asyncio.to_thread(_write)


async def append_file(path: str | Path, data: bytes | str) -> int:
    raw = data.encode("utf-8") if isinstance(data, str) else data

    def _append() -> int:
        with open(path, "ab") as handle:
            return handle.write(raw)

    return await asyncio.to_thread(_append)


class EventLoopLagMonitor:
    """Samples event-loop scheduling lag (how late a periodic wakeup runs)."""

    def __init__(
        self,
        interval: float = 0.1,
        *,
        threshold: float | None = None,
        on_lag: Callable[[float], Any] | None = None,
        max_samples: int = 1000,
    ) -> None:
        self.interval = interval
        self.threshold = threshold
        self.on_lag = on_lag
        self.samples: deque[float] = deque(maxlen=max_samples)
        self._task: asyncio.Task[None] | None = None

    async def _run(self) -> None:
        loop = asyncio.get_running_loop()
        expected = loop.time() + self.interval
        while True:
            await asyncio.sleep(max(0.0, expected - loop.time()))
            now = loop.time()
            lag = max(0.0, now - expected)
            self.samples.append(lag)
            if self.threshold is not None and lag > self.threshold and self.on_lag:
                result = self.on_lag(lag)
                if asyncio.iscoroutine(result):
                    await result
            expected = now + self.interval

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.ensure_future(self._run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    @property
    def max_lag(self) -> float:
        return max(self.samples, default=0.0)

    @property
    def mean_lag(self) -> float:
        return sum(self.samples) / len(self.samples) if self.samples else 0.0


def run_coroutine_threadsafe(
    coro: Coroutine[Any, Any, T],
    loop: asyncio.AbstractEventLoop,
    *,
    timeout: float | None = None,
) -> T:
    """Run ``coro`` on ``loop`` from another thread and block for the result."""
    future = asyncio.run_coroutine_threadsafe(coro, loop)
    try:
        return future.result(timeout=timeout)
    except TimeoutError as exc:
        future.cancel()
        with contextlib.suppress(Exception):
            future.result(timeout=1)  # let cancellation settle on the loop
        raise SpanstackTimeoutError(f"coroutine timed out after {timeout}s") from exc


def sync_wait(coro: Coroutine[Any, Any, T], *, timeout: float | None = None) -> T:
    """Run a coroutine to completion from sync code (no running loop here)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        coro.close()
        raise RuntimeError(
            "sync_wait called from a running event loop; await the coroutine instead"
        )

    async def _with_timeout() -> T:
        async with timeout_scope(timeout):
            return await coro

    return asyncio.run(_with_timeout())


class AsyncBridge:
    """Owns a background event-loop thread for sync callers.

    ``bridge.run(coro)`` blocks the calling thread; ``bridge.submit(coro)``
    returns a ``concurrent.futures.Future``. Close with :meth:`close` or a
    ``with`` block.
    """

    def __init__(self, name: str = "spanstack-async-bridge") -> None:
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._serve, name=name, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    @property
    def loop(self) -> asyncio.AbstractEventLoop:
        return self._loop

    def submit(self, coro: Coroutine[Any, Any, T]) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self._loop)

    def run(self, coro: Coroutine[Any, Any, T], *, timeout: float | None = None) -> T:
        return run_coroutine_threadsafe(coro, self._loop, timeout=timeout)

    def close(self, *, timeout: float = 5.0) -> None:
        if self._loop.is_closed():
            return
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=timeout)
        self._loop.close()

    def __enter__(self) -> AsyncBridge:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()
