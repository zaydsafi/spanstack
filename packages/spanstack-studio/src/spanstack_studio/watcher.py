# Polling file watcher for Spanstack Studio (mtime/size snapshot diff).
from __future__ import annotations

import contextlib
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from spanstack_studio.workspace import IGNORED_DIRS, Workspace

# Event dicts: {"type": "file", "event": "created|modified|deleted", "path": rel}
EventCallback = Callable[[dict[str, Any]], None]


class FileWatcher:
    """Poll the workspace and emit created/modified/deleted events.

    ``interval`` is injectable; tests can call :meth:`poll_once` directly
    instead of waiting for the thread.  Ignored directories (``.git``,
    ``node_modules``, ...) are never descended into.
    """

    def __init__(
        self,
        workspace: Workspace,
        on_event: EventCallback,
        interval: float = 1.0,
    ) -> None:
        self.workspace = workspace
        self.on_event = on_event
        self.interval = max(0.05, interval)
        self._snapshot: dict[str, tuple[int, int]] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def _scan(self) -> dict[str, tuple[int, int]]:
        snapshot: dict[str, tuple[int, int]] = {}
        root = self.workspace.root
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in IGNORED_DIRS]
            for name in filenames:
                candidate = Path(dirpath) / name
                try:
                    stat = candidate.stat()
                except OSError:
                    continue
                snapshot[candidate.relative_to(root).as_posix()] = (
                    stat.st_mtime_ns,
                    stat.st_size,
                )
        return snapshot

    def poll_once(self) -> list[dict[str, Any]]:
        """Diff against the last snapshot, emit + return the events."""
        with self._lock:
            current = self._scan()
            previous = self._snapshot
            self._snapshot = current
        events: list[dict[str, Any]] = []
        for path in sorted(current):
            if path not in previous:
                events.append({"type": "file", "event": "created", "path": path})
            elif current[path] != previous[path]:
                events.append({"type": "file", "event": "modified", "path": path})
        for path in sorted(previous):
            if path not in current:
                events.append({"type": "file", "event": "deleted", "path": path})
        for event in events:
            # Subscriber errors must not kill the watcher.
            with contextlib.suppress(Exception):
                self.on_event(event)
        return events

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        with self._lock:
            self._snapshot = self._scan()  # baseline: no initial event flood
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="spanstack-studio-watcher", daemon=True
        )
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            self.poll_once()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        self._thread = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()
