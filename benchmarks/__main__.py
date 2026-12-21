"""``python -m benchmarks`` entry point (same options as ``spanstack bench``)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from benchmarks.harness import machine_specs
from benchmarks.report import render_results_markdown
from benchmarks.suites import SUITES, run_suites


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="benchmarks", description="Run Spanstack benchmark suites."
    )
    parser.add_argument(
        "suites",
        nargs="*",
        help=f"suites to run (default: all; available: {', '.join(SUITES)})",
    )
    parser.add_argument("--quick", action="store_true", help="reduced iteration counts (smoke run)")
    parser.add_argument("--json", metavar="PATH", help="also write raw results JSON")
    parser.add_argument(
        "--results-md",
        metavar="PATH",
        help="write a RESULTS.md-style report to PATH",
    )
    args = parser.parse_args(argv)
    try:
        results = run_suites(args.suites or None, quick=args.quick)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    payload = {
        "specs": machine_specs(),
        "quick": args.quick,
        "results": [r.to_dict() for r in results],
    }
    for result in results:
        print(
            f"{result.suite:<12} {result.name:<64} "
            f"p50={result.p50_seconds * 1000:9.3f}ms "
            f"{result.throughput_per_second:12.1f} {result.unit}/s"
        )
    if args.json:
        Path(args.json).write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"wrote {args.json}")
    if args.results_md:
        Path(args.results_md).write_text(render_results_markdown(payload), encoding="utf-8")
        print(f"wrote {args.results_md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
