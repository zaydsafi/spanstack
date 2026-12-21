# Single supervised worker process entry: `python -m spanstack_cli.worker_entry`.
# Spawned by spanstack_runtime.WorkerSupervisor (`spanstack start --workers N`).
# Handles SIGTERM by draining: stop accepting, finish in-flight requests
# (ThreadingHTTPServer.shutdown waits for serve_forever; daemon threads for
# in-flight handlers are given a brief grace by the supervisor).
from __future__ import annotations

import argparse
import signal
import threading

from spanstack_cli.devserver import serve
from spanstack_cli.loader import load_app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="spanstack-worker")
    parser.add_argument("--app", default="app.main:app")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reuse-port", action="store_true")
    args = parser.parse_args(argv)

    app = load_app(args.app)
    server = serve(app, host=args.host, port=args.port, reuse_port=args.reuse_port)
    print(f"worker serving {args.app} on http://{args.host}:{args.port}", flush=True)

    def _drain(signum: int, _frame: object) -> None:
        print(f"worker received signal {signum}; draining", flush=True)
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _drain)
    signal.signal(signal.SIGINT, _drain)
    try:
        server.serve_forever(poll_interval=0.1)
    finally:
        server.server_close()
    print("worker stopped", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
