"""Benchmark harness (Milestone 10).

Methodology, in brief (see docs/benchmarks.md for the full version):

* Every benchmark warms up first (untimed), then runs several
  repetitions.  Micro/throughput benchmarks time a batch of
  ``iterations`` calls per repetition; reported p50/p95/p99 are over
  the per-repetition mean per-operation times, so they describe
  run-to-run spread, not individual-call latency.  Latency benchmarks
  (HTTP) collect true per-request times.
* Peak memory is measured in a separate untimed run under
  ``tracemalloc`` (plus RSS before/after), so tracing overhead never
  pollutes the timings.
* Results are JSON-serializable dicts with machine specs attached.
  Numbers are only meaningful on the machine that produced them;
  nothing here claims Spanstack is faster than anything else.
"""

from __future__ import annotations

import gc
import os
import platform
import shutil
import statistics
import subprocess
import time
import tracemalloc
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any

__all__ = [
    "BenchResult",
    "bench_latencies",
    "bench_ops",
    "machine_specs",
    "percentile",
]


@dataclass
class BenchResult:
    suite: str
    name: str
    unit: str  # what one "op" is, e.g. "request", "encode", "job"
    iterations: int  # ops per repetition (or total ops for latency)
    repetitions: int
    p50_seconds: float
    p95_seconds: float
    p99_seconds: float
    mean_seconds: float
    throughput_per_second: float
    peak_traced_bytes: int | None = None
    rss_delta_bytes: int | None = None
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def percentile(values: list[float], pct: float) -> float:
    """Nearest-rank percentile of a non-empty list."""
    if not values:
        raise ValueError("percentile of empty list")
    ordered = sorted(values)
    rank = max(1, -(-len(ordered) * int(pct) // 100))  # ceil
    return ordered[min(rank, len(ordered)) - 1]


def _rss_bytes() -> int | None:
    try:
        with open("/proc/self/status", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


def _measure_memory(fn: Callable[[], Any], calls: int) -> tuple[int | None, int | None]:
    """Peak traced bytes + RSS delta for ``calls`` untimed invocations."""
    gc.collect()
    rss_before = _rss_bytes()
    started_here = not tracemalloc.is_tracing()
    if started_here:
        tracemalloc.start()
    else:
        tracemalloc.clear_traces()
    try:
        for _ in range(calls):
            fn()
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        if started_here:
            tracemalloc.stop()
    rss_after = _rss_bytes()
    delta = rss_after - rss_before if rss_before is not None and rss_after is not None else None
    return peak, delta


def bench_ops(
    suite: str,
    name: str,
    fn: Callable[[], Any],
    *,
    unit: str = "op",
    iterations: int = 1000,
    repetitions: int = 5,
    warmup: int = 3,
    notes: str = "",
    measure_memory: bool = True,
) -> BenchResult:
    """Time batches of ``iterations`` calls; per-op stats across reps."""
    for _ in range(warmup):
        fn()
    per_op: list[float] = []
    for _ in range(repetitions):
        gc.collect()
        start = time.perf_counter()
        for _ in range(iterations):
            fn()
        elapsed = time.perf_counter() - start
        per_op.append(elapsed / iterations)
    peak, rss_delta = (None, None)
    if measure_memory:
        peak, rss_delta = _measure_memory(fn, min(iterations, 100))
    mean = statistics.fmean(per_op)
    return BenchResult(
        suite=suite,
        name=name,
        unit=unit,
        iterations=iterations,
        repetitions=repetitions,
        p50_seconds=percentile(per_op, 50),
        p95_seconds=percentile(per_op, 95),
        p99_seconds=percentile(per_op, 99),
        mean_seconds=mean,
        throughput_per_second=1.0 / mean if mean > 0 else 0.0,
        peak_traced_bytes=peak,
        rss_delta_bytes=rss_delta,
        notes=notes,
    )


def bench_latencies(
    suite: str,
    name: str,
    fn: Callable[[], list[float]],
    *,
    unit: str = "request",
    repetitions: int = 3,
    warmup: bool = True,
    notes: str = "",
) -> BenchResult:
    """Collect true per-operation latencies; ``fn`` returns seconds/op.

    ``fn`` is responsible for its own concurrency and must return one
    latency per completed operation.  Throughput uses wall time of the
    timed repetitions (ops / elapsed), not 1/mean-latency, so it stays
    correct under concurrency.
    """
    if warmup:
        fn()
    latencies: list[float] = []
    total_ops = 0
    total_time = 0.0
    for _ in range(repetitions):
        gc.collect()
        start = time.perf_counter()
        batch = fn()
        total_time += time.perf_counter() - start
        latencies.extend(batch)
        total_ops += len(batch)
    mean = statistics.fmean(latencies) if latencies else 0.0
    return BenchResult(
        suite=suite,
        name=name,
        unit=unit,
        iterations=total_ops,
        repetitions=repetitions,
        p50_seconds=percentile(latencies, 50) if latencies else 0.0,
        p95_seconds=percentile(latencies, 95) if latencies else 0.0,
        p99_seconds=percentile(latencies, 99) if latencies else 0.0,
        mean_seconds=mean,
        throughput_per_second=total_ops / total_time if total_time > 0 else 0.0,
        notes=notes,
    )


@dataclass
class _Specs:
    date_utc: str
    os: str
    cpu_model: str
    cpu_count: int | None
    ram_bytes: int | None
    python: str
    rustc: str | None
    native_available: bool | None = None
    native_version: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _cpu_model() -> str:
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "unknown"


def _ram_bytes() -> int | None:
    try:
        with open("/proc/meminfo", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


def _rustc_version() -> str | None:
    rustc = shutil.which("rustc") or os.path.expanduser("~/.cargo/bin/rustc")
    if not os.path.exists(rustc):
        return None
    try:
        result = subprocess.run(
            [rustc, "--version"], capture_output=True, text=True, timeout=10, check=False
        )
        return result.stdout.strip() or None
    except (OSError, subprocess.TimeoutExpired):
        return None


def machine_specs() -> dict[str, Any]:
    """Specs of the machine running the benchmarks (for RESULTS.md)."""
    native_available: bool | None = None
    native_version: str | None = None
    try:
        from spanstack_runtime import capabilities

        caps = capabilities()
        native_available = bool(caps["native"])
        native_version = caps["native_version"]
    except Exception:  # noqa: BLE001 - specs must never crash a run
        pass
    specs = _Specs(
        date_utc=datetime.now(UTC).isoformat(timespec="seconds"),
        os=f"{platform.system()} {platform.release()} ({platform.machine()})",
        cpu_model=_cpu_model(),
        cpu_count=os.cpu_count(),
        ram_bytes=_ram_bytes(),
        python=platform.python_version(),
        rustc=_rustc_version(),
        native_available=native_available,
        native_version=native_version,
    )
    return specs.to_dict()
