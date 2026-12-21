# Unified dev orchestration (Milestone 5): backend + frontend.
#
# `spanstack dev` reads [frontend] from spanstack.toml. When a frontend is
# configured and its dependencies are installed, its dev command runs
# as a child process with prefixed log forwarding; the backend runs
# in-process. Ctrl-C / exit terminates children gracefully. Vanilla
# frontends are served statically by the backend (no child process).
from __future__ import annotations

import os
import shlex
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

from spanstack_frontend import FrontendConfig, detect_frontend, get_adapter


@dataclass
class ChildProcess:
    name: str
    argv: list[str]
    cwd: Path | None = None
    env: dict[str, str] = field(default_factory=dict)
    process: subprocess.Popen[str] | None = None
    _threads: list[threading.Thread] = field(default_factory=list)

    def start(self, out: TextIO | None = None) -> subprocess.Popen[str]:
        merged_env = {**os.environ, **self.env}
        self.process = subprocess.Popen(
            self.argv,
            cwd=str(self.cwd) if self.cwd else None,
            env=merged_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        stream = out or sys.stdout
        thread = threading.Thread(target=self._forward, args=(stream,), daemon=True)
        thread.start()
        self._threads.append(thread)
        return self.process

    def _forward(self, out: TextIO) -> None:
        assert self.process is not None and self.process.stdout is not None
        for line in self.process.stdout:
            print(
                f"[{self.name}] {line}",
                end="" if line.endswith("\n") else "\n",
                file=out,
                flush=True,
            )

    @property
    def running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def terminate(self, timeout: float = 5.0) -> None:
        if self.process is None or self.process.poll() is not None:
            return
        self.process.terminate()
        try:
            self.process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=timeout)


class DevOrchestrator:
    """Starts/stops named child processes with prefixed logs."""

    def __init__(self, out: TextIO | None = None) -> None:
        self.children: list[ChildProcess] = []
        self.out = out

    def add(
        self,
        name: str,
        argv: list[str],
        *,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
    ) -> ChildProcess:
        child = ChildProcess(name=name, argv=argv, cwd=cwd, env=env or {})
        self.children.append(child)
        return child

    def start_all(self) -> None:
        for child in self.children:
            child.start(out=self.out)

    def stop_all(self) -> None:
        for child in reversed(self.children):
            child.terminate()

    def wait(self) -> int:
        """Wait for the first child to exit; stop the rest. Returns its code."""
        try:
            while True:
                for child in self.children:
                    if child.process is not None:
                        code = child.process.poll()
                        if code is not None:
                            return int(code)
                threading.Event().wait(0.1)
        except KeyboardInterrupt:
            return 130
        finally:
            self.stop_all()


def frontend_dev_plan(
    root: Path,
    config: FrontendConfig,
    *,
    backend_url: str,
    frontend_dir: Path | None = None,
) -> dict[str, Any]:
    """Decide how to run the frontend; pure/unit-testable.

    Returns {action: subprocess|static|missing-deps|unsupported,
    argv, cwd, env, port, message}.
    """
    directory = frontend_dir or (root / config.directory)
    adapter = get_adapter(config.framework)
    if adapter is None:
        return {
            "action": "unsupported",
            "message": f"Unknown frontend framework {config.framework!r} in spanstack.toml",
            "directory": directory,
        }
    port = config.port or adapter.default_port
    env = dict(config.env)
    env.update(adapter.env_vars(backend_url))
    env.setdefault("PORT", str(port))
    if adapter.name == "vanilla":
        return {
            "action": "static",
            "directory": directory,
            "port": port,
            "env": env,
            "message": f"Serving vanilla frontend from {directory} via the backend",
        }
    if adapter.status == "planned" and not config.dev_command:
        return {
            "action": "unsupported",
            "directory": directory,
            "port": port,
            "env": env,
            "message": (
                f"{adapter.framework} support is planned; set dev_command in "
                "spanstack.toml [frontend] to run it under `spanstack dev` today"
            ),
        }
    detection = detect_frontend(directory)
    if not detection.has_node_modules:
        manager = config.package_manager or detection.package_manager
        return {
            "action": "missing-deps",
            "directory": directory,
            "port": port,
            "env": env,
            "message": (
                f"Frontend dependencies are not installed in {directory}. "
                f"Run `cd {directory} && {manager} install` or `spanstack dev --install`."
            ),
        }
    if config.dev_command:
        argv = shlex.split(config.dev_command)
    else:
        argv = adapter.dev_argv(port=port) or []
        # Honour the configured package manager for `npm run ...`.
        manager = config.package_manager or detection.package_manager
        if argv and argv[0] == "npm" and manager != "npm":
            argv[0] = manager
            if manager in ("pnpm", "yarn") and "--" in argv:
                argv.remove("--")
    return {
        "action": "subprocess",
        "argv": argv,
        "directory": directory,
        "port": port,
        "env": env,
        "message": f"Frontend ({adapter.framework}) at http://127.0.0.1:{port}",
    }


def install_frontend_deps(directory: Path, package_manager: str = "npm") -> int:
    print(f"Installing frontend dependencies in {directory} ({package_manager} install)…")
    return subprocess.run([package_manager, "install"], cwd=str(directory), check=False).returncode
