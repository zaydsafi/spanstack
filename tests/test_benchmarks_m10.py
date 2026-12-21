# Milestone 10 benchmark harness unit tests (fast; suites themselves
# are exercised via `spanstack bench --quick`, not in the test run).
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from benchmarks.harness import bench_latencies, bench_ops, machine_specs, percentile
from benchmarks.report import render_results_markdown
from benchmarks.suites import SUITES


def test_percentile() -> None:
    values = [float(i) for i in range(1, 101)]
    assert percentile(values, 50) == 50
    assert percentile(values, 95) == 95
    assert percentile(values, 99) == 99
    assert percentile([3.0], 99) == 3.0


def test_bench_ops_shape() -> None:
    result = bench_ops("test", "noop", lambda: None, iterations=100, repetitions=3, warmup=1)
    assert result.p50_seconds >= 0
    assert result.throughput_per_second > 0
    assert result.peak_traced_bytes is not None
    assert result.to_dict()["suite"] == "test"


def test_bench_latencies_throughput() -> None:
    result = bench_latencies("test", "fixed", lambda: [0.001] * 10, repetitions=2, warmup=False)
    assert result.iterations == 20
    assert result.p50_seconds == 0.001


def test_machine_specs_keys() -> None:
    specs = machine_specs()
    for key in ("date_utc", "os", "cpu_model", "cpu_count", "python", "rustc"):
        assert key in specs


def test_suites_registry_complete() -> None:
    assert set(SUITES) == {
        "http",
        "routing",
        "json",
        "native",
        "template",
        "validation",
        "orm",
        "language",
        "ai",
        "data",
        "queue",
        "cache",
    }


def test_report_rendering_includes_losses_and_not_run() -> None:
    payload = {
        "specs": machine_specs(),
        "quick": True,
        "results": [
            {
                "suite": "native",
                "name": "thing [native]",
                "unit": "op",
                "iterations": 10,
                "repetitions": 3,
                "p50_seconds": 0.002,
                "p95_seconds": 0.003,
                "p99_seconds": 0.004,
                "mean_seconds": 0.002,
                "throughput_per_second": 500.0,
                "peak_traced_bytes": 1024,
                "rss_delta_bytes": None,
                "notes": "",
            },
            {
                "suite": "native",
                "name": "thing [python fallback]",
                "unit": "op",
                "iterations": 10,
                "repetitions": 3,
                "p50_seconds": 0.001,
                "p95_seconds": 0.001,
                "p99_seconds": 0.001,
                "mean_seconds": 0.001,
                "throughput_per_second": 1000.0,
                "peak_traced_bytes": 512,
                "rss_delta_bytes": None,
                "notes": "",
            },
        ],
    }
    markdown = render_results_markdown(payload)
    assert "SLOWER" in markdown
    assert "NOT RUN" in markdown
    assert "Django" in markdown
