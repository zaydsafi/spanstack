"""Spanstack benchmark suite (Milestone 10).

Run from the repository root:

    spanstack bench [suite ...] [--quick] [--json out.json]
    python -m benchmarks [suite ...] [--quick] [--json out.json]

See docs/benchmarks.md for methodology and benchmarks/RESULTS.md for
the last recorded full run.  No performance claims are made beyond
what was measured on the machine that produced a given report.
"""

from benchmarks.harness import BenchResult, bench_latencies, bench_ops, machine_specs
from benchmarks.suites import SUITES, run_suites

__all__ = [
    "SUITES",
    "BenchResult",
    "bench_latencies",
    "bench_ops",
    "machine_specs",
    "run_suites",
]
