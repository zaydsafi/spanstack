# Managed process pool (Milestone 10): pickle-safe named tasks, timeout,
# restart-on-crash and max-tasks-per-child over concurrent.futures.
#
# Tasks are registered by name with @process_task and submitted by name, so
# callers never pass closures (which do not pickle). On POSIX the default
# start method is "fork" (children inherit the registry); with "spawn" the
# defining module is imported in the child and the function resolved by
# qualified name, so task functions must live at module level.
from __future__ import annotations

import concurrent.futures
import contextlib
import importlib
import multiprocessing
import os
import threading
from collections.abc import Callable
from typing import Any

_REGISTRY: dict[str, Callable[..., Any]] = {}
_REGISTRY_LOCK = threading.Lock()


def process_task(
    name: str | None = None,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Register a function as a named process-pool task."""

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        task_name = name or f"{func.__module__}:{func.__qualname__}"
        with _REGISTRY_LOCK:
            _REGISTRY[task_name] = func
        func.__spanstack_task_name__ = task_name  # type: ignore[attr-defined]
        return func

    return decorator


def registered_tasks() -> list[str]:
    with _REGISTRY_LOCK:
        return sorted(_REGISTRY)


def _resolve(name: str) -> Callable[..., Any]:
    with _REGISTRY_LOCK:
        func = _REGISTRY.get(name)
    if func is not None:
        return func
    # Spawn path: "module:qualname" — import and resolve, then cache.
    if ":" in name:
        module_name, qualname = name.split(":", 1)
        obj: Any = importlib.import_module(module_name)
        for part in qualname.split("."):
            obj = getattr(obj, part)
        if callable(obj):
            with _REGISTRY_LOCK:
                _REGISTRY[name] = obj
            return obj  # type: ignore[return-value]
    raise KeyError(f"unknown process task {name!r}; registered: {registered_tasks()}")


def _run_task(name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
    return _resolve(name)(*args, **kwargs)


class WorkerCrashError(RuntimeError):
    """A pool worker process died while running a task (pool was restarted)."""


class ManagedProcessPool:
    """Process pool with named tasks, timeouts and crash recovery.

    - ``submit(name, *args, **kwargs)`` returns a Future; ``run(...)``
      blocks with an optional timeout.
    - If a worker crashes (BrokenProcessPool), the pool is recreated for
      subsequent work and the crashed task raises :class:`WorkerCrashError`
      (tasks are not silently retried — they may not be idempotent).
    - ``max_tasks_per_child`` recycles the pool after roughly that many
      tasks per worker (bounds memory growth). Implemented at wrapper
      level because ProcessPoolExecutor's own option rejects fork.
    - A timed-out ``run`` raises TimeoutError; the task itself cannot be
      killed individually, so by default the whole pool is terminated and
      recreated (``terminate_on_timeout=True``) to guarantee progress.
    """

    def __init__(
        self,
        max_workers: int | None = None,
        *,
        max_tasks_per_child: int | None = None,
        start_method: str | None = None,
        terminate_on_timeout: bool = True,
    ) -> None:
        self.max_workers = max_workers or min(4, os.cpu_count() or 1)
        self.max_tasks_per_child = max_tasks_per_child
        if start_method is None:
            start_method = "fork" if "fork" in multiprocessing.get_all_start_methods() else "spawn"
        self.start_method = start_method
        self.terminate_on_timeout = terminate_on_timeout
        self._lock = threading.Lock()
        self._pool = self._new_pool()
        self._pending: set[concurrent.futures.Future[Any]] = set()
        self._tasks_since_restart = 0
        self.restarts = 0
        self.completed = 0
        self.failed = 0

    def _new_pool(self) -> concurrent.futures.ProcessPoolExecutor:
        return concurrent.futures.ProcessPoolExecutor(
            max_workers=self.max_workers,
            mp_context=multiprocessing.get_context(self.start_method),
        )

    def _restart(self) -> None:
        with self._lock:
            old, self._pool = self._pool, self._new_pool()
            self.restarts += 1
            self._tasks_since_restart = 0
            self._pending.clear()
        with contextlib.suppress(Exception):
            old.shutdown(wait=False, cancel_futures=True)

    def submit(self, name: str, *args: Any, **kwargs: Any) -> concurrent.futures.Future[Any]:
        _resolve(name)  # fail fast in the parent for unknown names
        with self._lock:
            recycle_at = (
                self.max_tasks_per_child * self.max_workers if self.max_tasks_per_child else None
            )
            should_recycle = (
                recycle_at is not None
                and self._tasks_since_restart >= recycle_at
                and not self._pending
            )
        if should_recycle:
            self._restart()
        with self._lock:
            pool = self._pool
            self._tasks_since_restart += 1
        try:
            future = pool.submit(_run_task, name, args, kwargs)
        except concurrent.futures.BrokenExecutor as exc:
            self._restart()
            raise WorkerCrashError(
                f"worker crashed before running {name!r}; pool restarted"
            ) from exc
        with self._lock:
            self._pending.add(future)
        future.add_done_callback(lambda done: self._pending.discard(done))
        return future

    def run(
        self,
        name: str,
        *args: Any,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> Any:
        future = self.submit(name, *args, **kwargs)
        try:
            result = future.result(timeout=timeout)
        except concurrent.futures.TimeoutError as exc:
            self.failed += 1
            if self.terminate_on_timeout:
                self._restart()
            raise TimeoutError(f"process task {name!r} timed out after {timeout}s") from exc
        except concurrent.futures.BrokenExecutor as exc:
            self.failed += 1
            self._restart()
            raise WorkerCrashError(
                f"worker crashed while running {name!r}; pool restarted"
            ) from exc
        except BaseException:
            self.failed += 1
            raise
        self.completed += 1
        return result

    def map(self, name: str, items: list[Any], *, timeout: float | None = None) -> list[Any]:
        """Run ``name(item)`` for each item, preserving order."""
        futures = [self.submit(name, item) for item in items]
        return [future.result(timeout=timeout) for future in futures]

    def shutdown(self, *, wait: bool = True) -> None:
        with self._lock:
            pool = self._pool
        pool.shutdown(wait=wait, cancel_futures=not wait)

    def __enter__(self) -> ManagedProcessPool:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.shutdown()
