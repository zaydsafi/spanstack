# Queue commands for `spanstack queue ...` (Milestone 10) plus
# `spanstack start` / `spanstack workers status` (worker supervisor).
# spanstack_queues is imported lazily so --help/doctor work without it.
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from spanstack_cli.loader import load_app


def _queue_from_args(args: argparse.Namespace) -> Any:
    """Build a Queue from --db/--app.

    --app loads ``module:attribute`` where the attribute is a Queue, a
    HandlerRegistry, or a callable taking a Queue to register handlers on.
    Without --app, handlers are empty (stats/failed/retry/flush still work;
    `work` will dead-letter unknown jobs after retries).
    """
    try:
        from spanstack_queues import MemoryBackend, Queue, SQLiteBackend
    except ImportError as exc:
        raise RuntimeError(
            "spanstack-queues package is not installed; install the spanstack-queues "
            "workspace package to use `spanstack queue` commands"
        ) from exc
    db = getattr(args, "db", None) or os.environ.get("SPANSTACK_QUEUE_DB")
    backend = SQLiteBackend(db) if db else MemoryBackend()
    queue = Queue(backend)
    app_spec = getattr(args, "app", None)
    if app_spec:
        loaded = load_app(app_spec)
        if isinstance(loaded, Queue):
            # Keep the CLI-selected backend unless the app queue has its own
            # persistent backend and no --db was given.
            if db:
                loaded.backend = backend
            return loaded
        from spanstack_queues import HandlerRegistry

        if isinstance(loaded, HandlerRegistry):
            queue.registry = loaded
        elif callable(loaded):
            loaded(queue)
        else:
            raise RuntimeError(
                f"--app {app_spec!r} must be a Queue, HandlerRegistry, or "
                "callable(queue) registering handlers"
            )
    return queue


def _fail(exc: Exception) -> int:
    print(f"error: {exc}", file=sys.stderr)
    return 1


def _cmd_work(args: argparse.Namespace) -> int:
    try:
        queue = _queue_from_args(args)
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        return _fail(exc)
    worker = queue.worker(
        queues=[args.queue] if args.queue else None,
        concurrency=args.concurrency,
    )
    print(
        f"spanstack queue worker: queues={worker.queues} concurrency={args.concurrency}"
        + (" (once)" if args.once else "")
        + (f" max-jobs={args.max_jobs}" if args.max_jobs else " (Ctrl+C to stop)")
    )
    try:
        processed = worker.run_sync(max_jobs=args.max_jobs, once=args.once)
    except KeyboardInterrupt:
        print("\nStopping queue worker.")
        return 0
    print(f"Processed {processed} job(s).")
    return 0


def _cmd_stats(args: argparse.Namespace) -> int:
    try:
        queue = _queue_from_args(args)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    print(json.dumps(queue.stats(), indent=2, sort_keys=True))
    return 0


def _cmd_failed(args: argparse.Namespace) -> int:
    try:
        queue = _queue_from_args(args)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    failed = queue.failed(queue=args.queue)
    if not failed:
        print("No failed (dead-letter) jobs.")
        return 0
    for job in failed:
        print(
            f"{job.id}  queue={job.queue} name={job.name} attempts={job.attempts} "
            f"error={job.last_error}"
        )
    return 0


def _cmd_retry(args: argparse.Namespace) -> int:
    try:
        queue = _queue_from_args(args)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    if args.all:
        retried = sum(1 for job in queue.failed() if queue.retry_failed(job.id))
        print(f"Retried {retried} dead-letter job(s).")
        return 0
    if not args.job_id:
        print(
            "error: give a job id or --all (see `spanstack queue failed` for dead-letter job ids)",
            file=sys.stderr,
        )
        return 2
    if queue.retry_failed(args.job_id):
        print(f"Job {args.job_id} moved back to pending.")
        return 0
    print(f"error: job {args.job_id} not found in dead-letter queue", file=sys.stderr)
    return 1


def _cmd_flush(args: argparse.Namespace) -> int:
    try:
        queue = _queue_from_args(args)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    removed = queue.flush(queue=args.queue)
    print(f"Flushed {removed} job(s)" + (f" from queue {args.queue!r}." if args.queue else "."))
    return 0


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--db",
        help="SQLite queue database path (default: $SPANSTACK_QUEUE_DB or in-memory)",
    )
    parser.add_argument("--app", help="Handlers spec module:attribute (Queue/registry/callable)")


def add_queue_commands(subparsers: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    queue_parser = subparsers.add_parser(
        "queue", help="Background jobs: work, stats, failed, retry, flush"
    )
    sub = queue_parser.add_subparsers(dest="queue_command")

    work = sub.add_parser("work", help="Run a queue worker")
    _add_common(work)
    work.add_argument("--queue", help="Queue name (default: default)")
    work.add_argument("--concurrency", type=int, default=4)
    work.add_argument("--once", action="store_true", help="Drain claimable jobs, then exit")
    work.add_argument("--max-jobs", type=int, help="Exit after processing N jobs")
    work.set_defaults(func=_cmd_work)

    stats = sub.add_parser("stats", help="Show queue statistics as JSON")
    _add_common(stats)
    stats.set_defaults(func=_cmd_stats)

    failed = sub.add_parser("failed", help="List dead-letter jobs")
    _add_common(failed)
    failed.add_argument("--queue", help="Only this queue")
    failed.set_defaults(func=_cmd_failed)

    retry = sub.add_parser("retry", help="Retry a dead-letter job (or --all)")
    _add_common(retry)
    retry.add_argument("job_id", nargs="?", help="Dead-letter job id")
    retry.add_argument("--all", action="store_true", help="Retry all dead-letter jobs")
    retry.set_defaults(func=_cmd_retry)

    flush = sub.add_parser("flush", help="Delete jobs (all, or one --queue)")
    _add_common(flush)
    flush.add_argument("--queue", help="Only this queue")
    flush.set_defaults(func=_cmd_flush)

    queue_parser.set_defaults(func=lambda _args: (queue_parser.print_help(), 0)[1])


# -- Worker supervisor commands -------------------------------------------------


def _cmd_start(args: argparse.Namespace) -> int:
    from spanstack_runtime import WorkerSupervisor

    supervisor = WorkerSupervisor(
        args.app,
        host=args.host,
        port=args.port,
        workers=args.workers,
        reuse_port=not args.no_reuse_port,
        state_file=args.state_file,
        health_path=None if args.health_path == "none" else args.health_path,
    )
    print(
        f"Spanstack start: {args.workers} worker(s), app={args.app}, "
        f"http://{args.host}:{args.port} (Ctrl+C to stop)"
    )
    return supervisor.run()


def _cmd_workers_status(args: argparse.Namespace) -> int:
    from spanstack_runtime import read_state

    state = read_state(args.state_file)
    if state is None:
        print(
            f"error: no supervisor state at {args.state_file} "
            "(is `spanstack start` running with that --state-file?)",
            file=sys.stderr,
        )
        return 1
    print(
        f"supervisor pid={state.get('supervisor_pid')} app={state.get('app')} "
        f"{state.get('host')}:{state.get('port')} reuse_port={state.get('reuse_port')}"
    )
    for worker in state.get("workers", []):
        rss_mb = (worker.get("rss_bytes") or 0) / (1024 * 1024)
        print(
            f"  worker-{worker['index']} pid={worker.get('pid')} port={worker['port']} "
            f"status={worker['status']} restarts={worker['restarts']} "
            f"cpu={worker.get('cpu_seconds', 0)}s rss={rss_mb:.1f}MB "
            f"alive={worker.get('alive', '?')}"
        )
    return 0


def add_worker_commands(subparsers: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    start = subparsers.add_parser(
        "start", help="Run the app under the worker supervisor (--workers N)"
    )
    start.add_argument("--app", default="app.main:app", help="App spec module:attribute")
    start.add_argument("--host", default="127.0.0.1")
    start.add_argument("--port", type=int, default=8000)
    start.add_argument("--workers", type=int, default=2)
    start.add_argument(
        "--no-reuse-port",
        action="store_true",
        help="Port-per-worker (port, port+1, ...) instead of SO_REUSEPORT",
    )
    start.add_argument(
        "--state-file",
        default=str(Path(".spanstack-workers.json")),
        help="Supervisor state file for `spanstack workers status`",
    )
    start.add_argument(
        "--health-path",
        default="/health",
        help="Health check path, or 'none' for bare TCP checks",
    )
    start.set_defaults(func=_cmd_start)

    workers = subparsers.add_parser("workers", help="Inspect supervised workers")
    sub = workers.add_subparsers(dest="workers_command")
    status = sub.add_parser("status", help="Show worker status from the state file")
    status.add_argument("--state-file", default=str(Path(".spanstack-workers.json")))
    status.set_defaults(func=_cmd_workers_status)
    workers.set_defaults(func=lambda _args: (workers.print_help(), 0)[1])
