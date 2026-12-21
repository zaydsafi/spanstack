# `spanstack bench [suite ...] [--quick] [--json PATH] [--results-md PATH]`
# (Milestone 10).  The benchmark suite lives in the repository's
# benchmarks/ package (it is a development tool, not shipped inside
# spanstack-cli), so it is located from the current directory upwards or
# via SPANSTACK_BENCH_DIR.  Outside a Spanstack checkout the command fails
# with a clear message instead of pretending to benchmark.
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any


def _find_benchmarks() -> Path | None:
    env = os.environ.get("SPANSTACK_BENCH_DIR")
    candidates = [Path(env)] if env else []
    cwd = Path.cwd()
    candidates.extend([cwd, *cwd.parents])
    for candidate in candidates:
        if (candidate / "benchmarks" / "suites.py").is_file():
            return candidate
        if candidate.name == "benchmarks" and (candidate / "suites.py").is_file():
            return candidate.parent
    return None


def _cmd_bench(args: argparse.Namespace) -> int:
    root = _find_benchmarks()
    if root is None:
        print(
            "error: benchmarks/ package not found; run `spanstack bench` from a "
            "Spanstack repository checkout (or set SPANSTACK_BENCH_DIR to its root)",
            file=sys.stderr,
        )
        return 2
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from benchmarks.__main__ import main as bench_main

    argv: list[str] = list(args.suites or [])
    if args.quick:
        argv.append("--quick")
    if args.json:
        argv.extend(["--json", args.json])
    if args.results_md:
        argv.extend(["--results-md", args.results_md])
    return int(bench_main(argv))


def add_bench_commands(subparsers: Any) -> None:
    bench = subparsers.add_parser("bench", help="Run benchmark suites (from a Spanstack checkout)")
    bench.add_argument(
        "suites",
        nargs="*",
        help="suites: http routing json native template validation orm "
        "language ai data queue cache (default: all)",
    )
    bench.add_argument("--quick", action="store_true", help="reduced iteration counts (smoke run)")
    bench.add_argument("--json", metavar="PATH", help="also write raw results JSON")
    bench.add_argument("--results-md", metavar="PATH", help="write a RESULTS.md-style report")
    bench.set_defaults(func=_cmd_bench)
