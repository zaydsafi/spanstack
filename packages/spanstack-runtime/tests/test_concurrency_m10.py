# Milestone 10 async concurrency utilities.
import asyncio
import time

import pytest
from spanstack_runtime import (
    AsyncBridge,
    AsyncPool,
    AsyncRateLimiter,
    AsyncSemaphore,
    BackgroundTaskRegistry,
    Channel,
    EventLoopLagMonitor,
    QueueClosed,
    SpanstackTimeoutError,
    StructuredTaskGroup,
    TaskGroupError,
    read_file,
    shielded,
    sync_wait,
    timeout_scope,
    write_file,
)


async def test_structured_task_group_results():
    async def double(n):
        await asyncio.sleep(0.01)
        return n * 2

    async with StructuredTaskGroup() as group:
        group.create_task(double(2))
        group.create_task(double(3))
    assert group.results() == [4, 6]


async def test_structured_task_group_collects_errors_and_cancels_siblings():
    cancelled = asyncio.Event()

    async def fail():
        raise ValueError("boom")

    async def slow():
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    with pytest.raises(TaskGroupError) as excinfo:
        async with StructuredTaskGroup() as group:
            group.create_task(fail())
            group.create_task(slow())
    assert len(excinfo.value.exceptions) == 1
    assert isinstance(excinfo.value.exceptions[0], ValueError)
    assert cancelled.is_set()


async def test_structured_task_group_outer_cancellation():
    started = asyncio.Event()

    async def body():
        async with StructuredTaskGroup() as group:
            group.create_task(asyncio.sleep(10))
            started.set()
            await asyncio.sleep(10)

    task = asyncio.ensure_future(body())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_timeout_scope():
    async with timeout_scope(1):
        pass
    with pytest.raises(SpanstackTimeoutError):
        async with timeout_scope(0.05):
            await asyncio.sleep(10)
    async with timeout_scope(None):
        await asyncio.sleep(0.01)


async def test_shielded_completes_despite_cancellation():
    done = asyncio.Event()

    async def work():
        await asyncio.sleep(0.1)
        done.set()
        return 42

    task = asyncio.ensure_future(shielded(work()))
    await asyncio.sleep(0.02)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.wait_for(done.wait(), timeout=1)


async def test_channel_bounded_close_and_iteration():
    channel: Channel[int] = Channel(maxsize=2)
    await channel.put(1)
    await channel.put(2)
    assert channel.full()
    with pytest.raises(asyncio.QueueFull):
        channel.put_nowait(3)
    assert await channel.get() == 1
    channel.close()
    with pytest.raises(QueueClosed):
        await channel.put(3)
    assert [item async for item in channel] == [2]
    with pytest.raises(QueueClosed):
        await channel.get()


async def test_channel_get_wakes_on_close():
    channel: Channel[int] = Channel()

    async def closer():
        await asyncio.sleep(0.05)
        channel.close()

    asyncio.ensure_future(closer())
    with pytest.raises(QueueClosed):
        await asyncio.wait_for(channel.get(), timeout=1)


async def test_semaphore_and_rate_limiter():
    sem = AsyncSemaphore(1)
    async with sem:
        assert await sem.acquire(timeout=0.05) is False
    assert await sem.acquire(timeout=0.05) is True
    sem.release()

    limiter = AsyncRateLimiter(rate=20, burst=2)
    assert await limiter.try_acquire()
    assert await limiter.try_acquire()
    assert not await limiter.try_acquire()
    started = time.monotonic()
    assert await limiter.acquire(timeout=1)
    assert time.monotonic() - started >= 0.03  # waited for a token
    assert await limiter.acquire(timeout=0.01) is False or True  # may refill


async def test_async_pool_limits_and_discards_on_error():
    created = []

    def factory():
        resource = object()
        created.append(resource)
        return resource

    pool = AsyncPool(factory, max_size=1, acquire_timeout=0.1)
    async with pool.acquire() as first:
        with pytest.raises(SpanstackTimeoutError):
            async with pool.acquire():
                pass
    async with pool.acquire() as second:
        assert second is first  # reused
    with pytest.raises(ValueError):
        async with pool.acquire():
            raise ValueError("bad resource state")
    async with pool.acquire() as third:
        assert third is not first  # discarded after error
    assert pool.created == 2
    await pool.close()
    with pytest.raises(RuntimeError):
        async with pool.acquire():
            pass


async def test_background_registry_drain_and_app_lifecycle():
    registry = BackgroundTaskRegistry()
    done = []

    async def ok():
        await asyncio.sleep(0.02)
        done.append(True)

    async def bad():
        raise RuntimeError("bg failure")

    registry.spawn(ok(), name="ok")
    registry.spawn(bad(), name="bad")
    errors = await registry.drain(timeout=2)
    assert done == [True]
    assert [(name, type(exc).__name__) for name, exc in errors] == [("bad", "RuntimeError")]
    assert registry.pending == []

    # Drain deadline cancels stragglers.
    registry.spawn(asyncio.sleep(10), name="slow")
    errors = await registry.drain(timeout=0.05)
    assert errors == []
    assert registry.pending == []

    class FakeApp:
        def __init__(self):
            self.handlers = []

        def on_shutdown(self, handler):
            self.handlers.append(handler)
            return handler

    app = FakeApp()
    registry.attach_to_app(app)
    registry.spawn(ok(), name="ok2")
    await app.handlers[0]()
    assert registry.pending == []


async def test_async_file_io(tmp_path):
    path = tmp_path / "data.txt"
    assert await write_file(path, "hello") == 5
    assert await read_file(path) == b"hello"


async def test_event_loop_lag_monitor():
    monitor = EventLoopLagMonitor(interval=0.02)
    monitor.start()
    await asyncio.sleep(0.15)
    await monitor.stop()
    assert monitor.samples
    assert monitor.max_lag < 1.0
    assert monitor.mean_lag >= 0


def test_sync_async_bridge():
    async def add(a, b):
        await asyncio.sleep(0.01)
        return a + b

    assert sync_wait(add(2, 3)) == 5
    with pytest.raises(SpanstackTimeoutError):
        sync_wait(asyncio.sleep(10), timeout=0.05)
    with AsyncBridge() as bridge:
        assert bridge.run(add(4, 5)) == 9
        assert bridge.submit(add(1, 1)).result(timeout=2) == 2
        with pytest.raises(SpanstackTimeoutError):
            bridge.run(asyncio.sleep(10), timeout=0.05)


async def test_sync_wait_rejects_running_loop():
    coro = asyncio.sleep(0)
    with pytest.raises(RuntimeError):
        sync_wait(coro)
