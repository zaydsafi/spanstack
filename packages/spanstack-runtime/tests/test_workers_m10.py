# Milestone 10 workers: managed process pool + real subprocess supervisor.
import os
import signal
import socket
import time
import urllib.request

import pytest
from spanstack_runtime import (
    ManagedProcessPool,
    WorkerCrashError,
    WorkerSupervisor,
    process_task,
    read_state,
)


@process_task("test_double")
def _double(n):
    return n * 2


@process_task("test_crash")
def _crash():
    os._exit(3)


@process_task("test_sleep")
def _sleep(seconds):
    time.sleep(seconds)
    return seconds


def test_process_pool_named_tasks_map_and_timeout():
    with ManagedProcessPool(max_workers=2, max_tasks_per_child=10) as pool:
        assert pool.run("test_double", 21) == 42
        assert pool.map("test_double", [1, 2, 3]) == [2, 4, 6]
        with pytest.raises(KeyError):
            pool.run("no_such_task")
        with pytest.raises(TimeoutError):
            pool.run("test_sleep", 5, timeout=0.2)
        # Pool was restarted after the timeout and still works.
        assert pool.run("test_double", 5) == 10
        assert pool.restarts >= 1


def test_process_pool_restart_on_crash():
    with ManagedProcessPool(max_workers=1) as pool:
        assert pool.run("test_double", 2) == 4
        with pytest.raises(WorkerCrashError):
            pool.run("test_crash")
        assert pool.run("test_double", 3) == 6  # restarted pool
        assert pool.restarts >= 1


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait_for(predicate, timeout=15.0, interval=0.1):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    return None


def test_supervisor_two_workers_kill_and_restart(tmp_path):
    (tmp_path / "worker_app.py").write_text(
        "from spanstack_core import Application\n"
        "app = Application('worker-test')\n"
        "@app.get('/health')\n"
        "async def health():\n"
        "    return {'status': 'ok'}\n"
        "@app.get('/')\n"
        "async def home():\n"
        "    return {'message': 'hi'}\n"
    )
    port = _free_port()
    state_file = tmp_path / "workers.json"
    logs: list[str] = []
    supervisor = WorkerSupervisor(
        "worker_app:app",
        host="127.0.0.1",
        port=port,
        workers=2,
        reuse_port=True,
        state_file=state_file,
        health_interval=0.2,
        restart_backoff=0.2,
        shutdown_grace=3,
        env={"PYTHONPATH": str(tmp_path)},
        log=logs.append,
    )
    supervisor.start()
    worker_pids: list[int] = []
    try:

        def healthy_state():
            state = read_state(state_file)
            if not state:
                return None
            workers = state["workers"]
            if len(workers) == 2 and all(w["status"] == "healthy" for w in workers):
                return state
            return None

        state = _wait_for(healthy_state)
        assert state is not None, f"workers never healthy; logs={logs}"
        worker_pids = [w["pid"] for w in state["workers"]]
        assert all(pid for pid in worker_pids)
        assert len(set(worker_pids)) == 2

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as resp:
            assert resp.status == 200

        victim = worker_pids[0]
        os.kill(victim, signal.SIGKILL)

        def restarted_state():
            state = read_state(state_file)
            if not state:
                return None
            workers = state["workers"]
            first = workers[0]
            if (
                first["pid"]
                and first["pid"] != victim
                and first["restarts"] >= 1
                and first["status"] == "healthy"
            ):
                return state
            return None

        state = _wait_for(restarted_state)
        assert state is not None, f"worker not restarted; logs={logs}"
        worker_pids = [w["pid"] for w in state["workers"]]
        assert any("worker-" in line for line in logs)  # prefixed logs
    finally:
        supervisor.stop()

    # No leaked processes after clean shutdown.
    for pid in worker_pids:
        assert _wait_for(lambda pid=pid: not os.path.exists(f"/proc/{pid}"), timeout=5), (
            f"worker pid {pid} leaked"
        )
    state = read_state(state_file)
    assert state is not None
    assert all(w["status"] == "stopped" for w in state["workers"])
