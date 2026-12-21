# Worker supervisor (Milestone 10): spawn N server worker subprocesses,
# health-check them, restart crashed workers with backoff, drain on SIGTERM,
# prefix logs, and publish a state file for `spanstack workers status`.
#
# Workers share one port via SO_REUSEPORT when ``reuse_port`` is set (the
# spanstack-cli worker entry enables it on the dev-server socket); otherwise
# worker i listens on ``port + i`` and a load balancer / reverse proxy is
# expected in front. SO_REUSEPORT needs Linux/BSD; on other platforms use
# port-per-worker.
from __future__ import annotations

import contextlib
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class WorkerInfo:
    index: int
    pid: int | None = None
    port: int = 0
    status: str = "starting"  # starting|healthy|unhealthy|restarting|stopped
    restarts: int = 0
    started_at: float = 0.0
    cpu_seconds: float = 0.0
    rss_bytes: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "pid": self.pid,
            "port": self.port,
            "status": self.status,
            "restarts": self.restarts,
            "started_at": self.started_at,
            "cpu_seconds": round(self.cpu_seconds, 3),
            "rss_bytes": self.rss_bytes,
        }


def proc_stats(pid: int) -> tuple[float, int]:
    """(cpu_seconds, rss_bytes) for ``pid`` from /proc; (0, 0) if unknown."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        # comm may contain spaces/parens; fields after the last ')'.
        fields = stat[stat.rindex(")") + 2 :].split()
        utime, stime = int(fields[11]), int(fields[12])
        ticks = os.sysconf("SC_CLK_TCK")
        cpu = (utime + stime) / ticks
        rss = 0
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                rss = int(line.split()[1]) * 1024
                break
        return cpu, rss
    except (OSError, ValueError, IndexError):
        return 0.0, 0


@dataclass
class _Worker:
    info: WorkerInfo
    process: subprocess.Popen[str] | None = None
    unhealthy_checks: int = 0
    next_restart_at: float = 0.0
    backoff: float = 0.5
    log_thread: threading.Thread | None = field(default=None, repr=False)


class WorkerSupervisor:
    """Supervise ``workers`` copies of a server command.

    ``command_for_worker(index, port)`` returns argv; the default runs the
    spanstack-cli worker entry (``python -m spanstack_cli.worker_entry``) serving
    ``app_spec``. Health: HTTP GET ``health_path`` (status < 500 counts as
    alive, so apps without a health route still pass) or bare TCP connect
    when ``health_path`` is None.
    """

    def __init__(
        self,
        app_spec: str = "app.main:app",
        *,
        host: str = "127.0.0.1",
        port: int = 8000,
        workers: int = 2,
        reuse_port: bool = True,
        state_file: str | Path | None = None,
        health_path: str | None = "/health",
        health_interval: float = 0.5,
        unhealthy_threshold: int = 3,
        restart_backoff: float = 0.5,
        restart_backoff_max: float = 10.0,
        shutdown_grace: float = 5.0,
        env: dict[str, str] | None = None,
        command_for_worker: Callable[[int, int], list[str]] | None = None,
        log: Callable[[str], Any] | None = None,
    ) -> None:
        if workers < 1:
            raise ValueError("workers must be >= 1")
        self.app_spec = app_spec
        self.host = host
        self.port = port
        self.worker_count = workers
        self.reuse_port = reuse_port
        self.state_file = Path(state_file) if state_file else None
        self.health_path = health_path
        self.health_interval = health_interval
        self.unhealthy_threshold = unhealthy_threshold
        self.restart_backoff = restart_backoff
        self.restart_backoff_max = restart_backoff_max
        self.shutdown_grace = shutdown_grace
        self.env = env
        self._command_for_worker = command_for_worker
        self._log = log or (lambda line: print(line, flush=True))
        self._workers: list[_Worker] = []
        self._stopping = threading.Event()
        self._monitor: threading.Thread | None = None

    # -- lifecycle -----------------------------------------------------------

    def worker_port(self, index: int) -> int:
        return self.port if self.reuse_port else self.port + index

    def _argv(self, index: int, port: int) -> list[str]:
        if self._command_for_worker is not None:
            return self._command_for_worker(index, port)
        argv = [
            sys.executable,
            "-m",
            "spanstack_cli.worker_entry",
            "--app",
            self.app_spec,
            "--host",
            self.host,
            "--port",
            str(port),
        ]
        if self.reuse_port:
            argv.append("--reuse-port")
        return argv

    def start(self) -> None:
        """Spawn all workers and the monitor thread (non-blocking)."""
        self._stopping.clear()
        self._workers = [
            _Worker(WorkerInfo(index=i, port=self.worker_port(i))) for i in range(self.worker_count)
        ]
        for worker in self._workers:
            self._spawn(worker)
        self._monitor = threading.Thread(
            target=self._monitor_loop, name="spanstack-supervisor", daemon=True
        )
        self._monitor.start()
        self._write_state()

    def run(self) -> int:
        """Blocking run: start, forward SIGTERM/SIGINT to a graceful drain."""
        self.start()
        self._log(
            f"[supervisor] {self.worker_count} worker(s) for {self.app_spec} "
            f"on {self.host}:{self.port}"
            f"{' (SO_REUSEPORT)' if self.reuse_port else ' (port per worker)'}"
        )
        previous: dict[signal.Signals, Any] = {}
        if threading.current_thread() is threading.main_thread():
            for sig in (signal.SIGTERM, signal.SIGINT):
                previous[sig] = signal.signal(sig, lambda *_: self._stopping.set())
        try:
            while not self._stopping.wait(timeout=0.2):
                pass
        except KeyboardInterrupt:
            pass
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)
            self.stop()
        return 0

    def stop(self) -> None:
        """Graceful drain: SIGTERM workers, wait grace, then SIGKILL."""
        self._stopping.set()
        processes = [w.process for w in self._workers if w.process is not None]
        for process in processes:
            if process.poll() is None:
                with contextlib.suppress(ProcessLookupError, OSError):
                    process.terminate()
        deadline = time.monotonic() + self.shutdown_grace
        for process in processes:
            remaining = max(0.0, deadline - time.monotonic())
            try:
                process.wait(timeout=remaining)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError, OSError):
                    process.kill()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    process.wait(timeout=2)
        for worker in self._workers:
            worker.info.status = "stopped"
            worker.info.pid = None
        if self._monitor is not None and self._monitor is not threading.current_thread():
            self._monitor.join(timeout=2)
        self._write_state()

    # -- internals -------------------------------------------------------------

    def _spawn(self, worker: _Worker) -> None:
        env = {**os.environ, **(self.env or {})}
        process = subprocess.Popen(
            self._argv(worker.info.index, worker.info.port),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=env,
        )
        worker.process = process
        worker.info.pid = process.pid
        worker.info.status = "starting"
        worker.info.started_at = time.time()
        worker.unhealthy_checks = 0
        worker.log_thread = threading.Thread(
            target=self._pump_logs, args=(worker, process), daemon=True
        )
        worker.log_thread.start()
        self._log(
            f"[supervisor] worker-{worker.info.index} pid={process.pid} port={worker.info.port}"
        )

    def _pump_logs(self, worker: _Worker, process: subprocess.Popen[str]) -> None:
        assert process.stdout is not None
        prefix = f"[worker-{worker.info.index}]"
        for line in process.stdout:
            self._log(f"{prefix} {line.rstrip()}")
        with contextlib.suppress(Exception):
            process.stdout.close()

    def _healthy(self, worker: _Worker) -> bool:
        if worker.process is None or worker.process.poll() is not None:
            return False
        if self.health_path is None:
            try:
                with socket.create_connection((self.host, worker.info.port), timeout=1):
                    return True
            except OSError:
                return False
        url = f"http://{self.host}:{worker.info.port}{self.health_path}"
        try:
            with urllib.request.urlopen(url, timeout=1) as response:
                return int(response.status) < 500
        except urllib.error.HTTPError as exc:
            return exc.code < 500
        except (urllib.error.URLError, OSError, TimeoutError):
            return False

    def _monitor_loop(self) -> None:
        while not self._stopping.wait(timeout=self.health_interval):
            now = time.monotonic()
            for worker in self._workers:
                if self._stopping.is_set():
                    break
                process = worker.process
                if process is not None and process.poll() is not None:
                    # Crashed/exited: schedule restart with backoff.
                    if worker.info.status != "restarting":
                        worker.info.status = "restarting"
                        worker.next_restart_at = now + worker.backoff
                        self._log(
                            f"[supervisor] worker-{worker.info.index} exited "
                            f"(code {process.returncode}); restarting in "
                            f"{worker.backoff:.1f}s"
                        )
                    if now >= worker.next_restart_at:
                        worker.info.restarts += 1
                        worker.backoff = min(worker.backoff * 2, self.restart_backoff_max)
                        self._spawn(worker)
                    continue
                if self._healthy(worker):
                    worker.info.status = "healthy"
                    worker.unhealthy_checks = 0
                    worker.backoff = self.restart_backoff
                else:
                    worker.unhealthy_checks += 1
                    worker.info.status = "unhealthy"
                    if worker.unhealthy_checks >= self.unhealthy_threshold and process:
                        self._log(
                            f"[supervisor] worker-{worker.info.index} failed "
                            f"{worker.unhealthy_checks} health checks; restarting"
                        )
                        with contextlib.suppress(ProcessLookupError, OSError):
                            process.terminate()
                        worker.unhealthy_checks = 0
                if worker.info.pid:
                    cpu, rss = proc_stats(worker.info.pid)
                    worker.info.cpu_seconds = cpu
                    worker.info.rss_bytes = rss
            self._write_state()

    def _write_state(self) -> None:
        if self.state_file is None:
            return
        state = {
            "supervisor_pid": os.getpid(),
            "app": self.app_spec,
            "host": self.host,
            "port": self.port,
            "reuse_port": self.reuse_port,
            "updated_at": time.time(),
            "workers": [worker.info.to_dict() for worker in self._workers],
        }
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_file.with_suffix(self.state_file.suffix + ".tmp")
            tmp.write_text(json.dumps(state, indent=2))
            tmp.replace(self.state_file)
        except OSError:
            pass

    def status(self) -> dict[str, Any]:
        return {
            "supervisor_pid": os.getpid(),
            "app": self.app_spec,
            "host": self.host,
            "port": self.port,
            "reuse_port": self.reuse_port,
            "workers": [worker.info.to_dict() for worker in self._workers],
        }


def read_state(state_file: str | Path) -> dict[str, Any] | None:
    """Read a supervisor state file, refreshing cpu/rss from /proc."""
    path = Path(state_file)
    try:
        state = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    for worker in state.get("workers", []):
        pid = worker.get("pid")
        if pid:
            cpu, rss = proc_stats(int(pid))
            worker["cpu_seconds"] = round(cpu, 3)
            worker["rss_bytes"] = rss
            worker["alive"] = Path(f"/proc/{pid}").exists()
    return state  # type: ignore[return-value]
