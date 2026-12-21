"""Memory profiling utilities (Milestone 10).

Small, dependency-free helpers for answering "where did the memory go?"
in a running Spanstack process and in tests:

* :func:`rss_bytes` / :func:`peak_rss_bytes` -- resident set size from
  ``/proc/self/status`` (Linux) with a ``resource`` fallback elsewhere.
* :func:`take_snapshot` / :class:`MemorySnapshot` -- tracemalloc
  snapshots with top-allocation listing and diffing between two points.
* :func:`deep_sizeof` -- recursive ``sys.getsizeof`` estimate for
  containers/objects (cycle-safe; an estimate, not an exact heap walk).
* :func:`assert_no_growth` / :class:`LeakCheck` -- context manager for
  tests: run a block repeatedly and fail if traced memory grows beyond
  a bound (catches unbounded caches/registries).
* :func:`format_bytes`, :func:`memory_report` -- human-readable output.

tracemalloc only traces Python allocations made while it is running and
adds overhead; enable it for diagnosis, not permanently in production.
RSS includes the interpreter, native extension and allocator arenas, so
it moves in coarse steps -- prefer tracemalloc diffs for leak hunting.
"""

from __future__ import annotations

import gc
import os
import sys
import tracemalloc
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

__all__ = [
    "LeakCheck",
    "MemoryGrowthError",
    "MemorySnapshot",
    "assert_no_growth",
    "deep_sizeof",
    "format_bytes",
    "memory_report",
    "peak_rss_bytes",
    "rss_bytes",
    "take_snapshot",
]


def format_bytes(count: float) -> str:
    """Human-readable byte count (``1536`` -> ``"1.5 KiB"``)."""
    value = float(count)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(value) < 1024 or unit == "TiB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TiB"  # pragma: no cover - unreachable


def rss_bytes(pid: int | None = None) -> int | None:
    """Current resident set size in bytes, or None when unavailable.

    Reads ``VmRSS`` from ``/proc/<pid>/status`` on Linux; falls back to
    ``resource.getrusage`` peak for the current process elsewhere.
    """
    target = pid or os.getpid()
    try:
        with open(f"/proc/{target}/status", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("VmRSS:"):
                    parts = line.split()
                    return int(parts[1]) * 1024  # reported in KiB
    except (OSError, ValueError, IndexError):
        pass
    if pid is None:
        return peak_rss_bytes()
    return None


def peak_rss_bytes() -> int | None:
    """Peak RSS of this process (``ru_maxrss``), or None if unavailable."""
    try:
        import resource
    except ImportError:  # pragma: no cover - non-POSIX
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # ru_maxrss is KiB on Linux, bytes on macOS.
    return int(peak) if sys.platform == "darwin" else int(peak) * 1024


def deep_sizeof(obj: Any, *, max_depth: int = 12) -> int:
    """Recursive size estimate in bytes (cycle-safe, depth-bounded).

    Walks dicts/lists/tuples/sets, ``__dict__`` and ``__slots__``.
    Shared sub-objects are counted once.  This is an estimate for
    comparing structures, not an exact heap measurement: allocator
    overhead, interned objects and C-side buffers are approximated by
    ``sys.getsizeof`` only.
    """
    seen: set[int] = set()

    def size(value: Any, depth: int) -> int:
        ident = id(value)
        if ident in seen:
            return 0
        seen.add(ident)
        total = sys.getsizeof(value)
        if depth >= max_depth:
            return total
        if isinstance(value, dict):
            total += sum(size(k, depth + 1) + size(v, depth + 1) for k, v in value.items())
        elif isinstance(value, (list, tuple, set, frozenset)):
            total += sum(size(item, depth + 1) for item in value)
        else:
            namespace = getattr(value, "__dict__", None)
            if isinstance(namespace, dict):
                total += size(namespace, depth + 1)
            for klass in type(value).__mro__:
                slots = klass.__dict__.get("__slots__")
                if slots:
                    names = (slots,) if isinstance(slots, str) else slots
                    for name in names:
                        if hasattr(value, name):
                            total += size(getattr(value, name), depth + 1)
        return total

    return size(obj, 0)


@dataclass
class AllocationStat:
    """One tracemalloc statistic row (file:line, size, count)."""

    location: str
    size_bytes: int
    count: int
    size_diff_bytes: int = 0
    count_diff: int = 0

    def __str__(self) -> str:
        diff = ""
        if self.size_diff_bytes:
            sign = "+" if self.size_diff_bytes > 0 else ""
            diff = f" ({sign}{format_bytes(self.size_diff_bytes)})"
        return f"{self.location}: {format_bytes(self.size_bytes)}{diff} in {self.count} blocks"


class MemorySnapshot:
    """A tracemalloc snapshot with diff/top helpers."""

    def __init__(self, snapshot: tracemalloc.Snapshot) -> None:
        self._snapshot = snapshot

    @property
    def total_bytes(self) -> int:
        return sum(stat.size for stat in self._snapshot.statistics("lineno"))

    def top(self, limit: int = 10) -> list[AllocationStat]:
        stats = self._snapshot.statistics("lineno")[:limit]
        return [AllocationStat(str(stat.traceback), stat.size, stat.count) for stat in stats]

    def diff(self, earlier: MemorySnapshot, limit: int = 10) -> list[AllocationStat]:
        """Allocations that grew most since ``earlier`` (largest first)."""
        rows = self._snapshot.compare_to(earlier._snapshot, "lineno")
        rows.sort(key=lambda row: row.size_diff, reverse=True)
        return [
            AllocationStat(str(row.traceback), row.size, row.count, row.size_diff, row.count_diff)
            for row in rows[:limit]
        ]

    def growth_since(self, earlier: MemorySnapshot) -> int:
        """Net traced-byte growth since ``earlier`` (may be negative)."""
        return self.total_bytes - earlier.total_bytes


def take_snapshot() -> MemorySnapshot:
    """Take a tracemalloc snapshot, starting tracing if needed."""
    if not tracemalloc.is_tracing():
        tracemalloc.start()
    return MemorySnapshot(tracemalloc.take_snapshot())


class MemoryGrowthError(AssertionError):
    """Raised by :func:`assert_no_growth` when the bound is exceeded."""


class LeakCheck:
    """Context manager asserting bounded traced-memory growth.

    Usage in a test::

        with LeakCheck(max_growth_bytes=64 * 1024) as check:
            for _ in range(100):
                do_work()
        print(check.growth_bytes)

    A ``gc.collect()`` runs before both measurements so unreachable
    cycles do not count as growth.  The bound should be generous:
    allocator arenas and interned strings make byte-exact assertions
    flaky.  The goal is catching *unbounded* growth (a cache or
    registry that keeps every entry), not accounting to the byte.
    """

    def __init__(self, max_growth_bytes: int = 256 * 1024) -> None:
        self.max_growth_bytes = max_growth_bytes
        self.growth_bytes: int | None = None
        self._before: MemorySnapshot | None = None
        self._started_tracing = False

    def __enter__(self) -> LeakCheck:
        if not tracemalloc.is_tracing():
            tracemalloc.start()
            self._started_tracing = True
        gc.collect()
        self._before = MemorySnapshot(tracemalloc.take_snapshot())
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if exc_type is not None:
            return  # do not mask the real failure
        gc.collect()
        after = MemorySnapshot(tracemalloc.take_snapshot())
        assert self._before is not None
        self.growth_bytes = after.growth_since(self._before)
        if self.growth_bytes > self.max_growth_bytes:
            top = "\n".join(f"  {row}" for row in after.diff(self._before, limit=5))
            raise MemoryGrowthError(
                f"traced memory grew by {format_bytes(self.growth_bytes)} "
                f"(bound {format_bytes(self.max_growth_bytes)}); top growth:\n{top}"
            )


@contextmanager
def assert_no_growth(max_growth_bytes: int = 256 * 1024) -> Iterator[LeakCheck]:
    """Context-manager form of :class:`LeakCheck` (test helper)."""
    check = LeakCheck(max_growth_bytes)
    with check:
        yield check


def memory_report(top: int = 5) -> str:
    """One-shot human-readable memory summary for logs/doctor output."""
    lines = []
    rss = rss_bytes()
    lines.append(f"rss: {format_bytes(rss) if rss is not None else 'unknown'}")
    peak = peak_rss_bytes()
    lines.append(f"peak rss: {format_bytes(peak) if peak is not None else 'unknown'}")
    if tracemalloc.is_tracing():
        current, traced_peak = tracemalloc.get_traced_memory()
        lines.append(f"traced: {format_bytes(current)} (peak {format_bytes(traced_peak)})")
        snapshot = MemorySnapshot(tracemalloc.take_snapshot())
        lines.extend(f"  {row}" for row in snapshot.top(top))
    else:
        lines.append("traced: tracemalloc not running")
    return "\n".join(lines)
