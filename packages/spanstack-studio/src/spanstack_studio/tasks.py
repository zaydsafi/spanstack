# Task runner for Spanstack Studio: argv-array subprocesses, no shell.
from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from spanstack_studio.errors import StudioError
from spanstack_studio.logs import LogStore
from spanstack_studio.workspace import Workspace

MAX_TASK_OUTPUT = 200_000
PRESETS: dict[str, list[str]] = {
    "test": ["spanstack", "test"],
    "doctor": ["spanstack", "doctor"],
    "routes": ["spanstack", "routes"],
}


def _now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


class TaskRunner:
    """Run and track background tasks inside the workspace.

    Output lines go to the task record (capped) and to the LogStore
    under source ``task:<id>``; ``on_update(task_dict)`` fires on start,
    on each output batch and on completion (bridged to /ws/events).
    """

    def __init__(
        self,
        workspace: Workspace,
        log_store: LogStore | None = None,
        on_update: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.workspace = workspace
        self.log_store = log_store
        self.on_update = on_update
        self._tasks: dict[str, dict[str, Any]] = {}
        self._processes: dict[str, subprocess.Popen[str]] = {}
        self._lock = threading.Lock()

    def run(self, argv: list[str] | None = None, preset: str | None = None) -> dict[str, Any]:
        if preset is not None:
            if preset not in PRESETS:
                raise StudioError(
                    f"unknown task preset {preset!r}; expected one of {sorted(PRESETS)}",
                    status=400,
                )
            argv = list(PRESETS[preset])
        if (
            not isinstance(argv, list)
            or not argv
            or not all(isinstance(item, str) and item for item in argv)
        ):
            raise StudioError("argv must be a non-empty array of strings", status=400)
        task_id = uuid.uuid4().hex[:12]
        task: dict[str, Any] = {
            "id": task_id,
            "argv": list(argv),
            "preset": preset,
            "status": "running",
            "exit_code": None,
            "output": "",
            "started_at": _now_iso(),
            "finished_at": None,
        }
        with self._lock:
            self._tasks[task_id] = task
        thread = threading.Thread(
            target=self._execute, args=(task,), name=f"spanstack-studio-task-{task_id}", daemon=True
        )
        thread.start()
        self._notify(task)
        return self._snapshot(task)

    def _execute(self, task: dict[str, Any]) -> None:
        task_id = str(task["id"])
        try:
            process = subprocess.Popen(
                task["argv"],
                cwd=str(self.workspace.root),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                text=True,
                start_new_session=True,
            )
        except OSError as exc:
            self._append_output(task, f"error: cannot start {task['argv'][0]!r}: {exc}\n")
            self._finish(task, "error", None)
            return
        with self._lock:
            self._processes[task_id] = process
            cancelled_early = task["status"] == "cancelled"
        if cancelled_early:
            self._terminate(process)
        assert process.stdout is not None
        for line in process.stdout:
            self._append_output(task, line)
            if self.log_store is not None:
                self.log_store.append("info", f"task:{task_id}", line.rstrip("\n"))
            self._notify(task)
        exit_code = process.wait()
        with self._lock:
            self._processes.pop(task_id, None)
            was_cancelled = task["status"] == "cancelled"
        self._finish(task, "cancelled" if was_cancelled else "exited", exit_code)

    def _append_output(self, task: dict[str, Any], text: str) -> None:
        with self._lock:
            task["output"] = (task["output"] + text)[-MAX_TASK_OUTPUT:]

    def _finish(self, task: dict[str, Any], status: str, exit_code: int | None) -> None:
        with self._lock:
            task["status"] = status
            task["exit_code"] = exit_code
            task["finished_at"] = _now_iso()
        if self.log_store is not None:
            level = "info" if status == "exited" and exit_code == 0 else "warning"
            self.log_store.append(level, f"task:{task['id']}", f"task {status} (exit {exit_code})")
        self._notify(task)

    def _notify(self, task: dict[str, Any]) -> None:
        if self.on_update is not None:
            with contextlib.suppress(Exception):
                self.on_update(self._snapshot(task))

    def _snapshot(self, task: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            return {**task, "argv": list(task["argv"])}

    def list_tasks(self) -> list[dict[str, Any]]:
        with self._lock:
            tasks = list(self._tasks.values())
        return [self._snapshot(task) for task in tasks]

    def get_task(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            task = self._tasks.get(task_id)
        if task is None:
            raise StudioError(f"no such task: {task_id!r}", status=404)
        return self._snapshot(task)

    @staticmethod
    def _terminate(process: subprocess.Popen[str]) -> None:
        if process.poll() is not None:
            return
        with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
            os.killpg(os.getpgid(process.pid), signal.SIGTERM)

    def cancel(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            task = self._tasks.get(task_id)
            process = self._processes.get(task_id)
            if task is not None and task["status"] == "running":
                task["status"] = "cancelled"
        if task is None:
            raise StudioError(f"no such task: {task_id!r}", status=404)
        if process is not None:
            self._terminate(process)
        return self._snapshot(task)
