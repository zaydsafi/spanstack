# .spans debugger for Spanstack Studio (Milestone 7).
#
# A DebugSession runs one .spans file in a worker thread via the
# language loader, with the interpreter's debug hook installed.  The
# hook runs on the debug thread before each statement; when a breakpoint
# / step / pause condition matches it publishes a "stopped" snapshot and
# blocks on a condition variable until a control method (resume, step_*,
# stop) or an evaluate request arrives from another thread.
#
# Python debugging is PLANNED, not implemented: launching a .py file is
# an explicit error, never a fake session.
#
# Known limits: stop/pause take effect at the next Spanstack statement (a
# long-running Python interop call cannot be interrupted); breakpoints
# inside expressions evaluated via evaluate() do not pause; ``finally``
# blocks still run on stop.
from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from spanstack_language import SpanstackRuntimeError, SpanstackSyntaxError, parse_source, run_file
from spanstack_language.interpreter import display

from spanstack_studio.errors import StudioError
from spanstack_studio.workspace import Workspace

EventCallback = Callable[[dict[str, Any]], None]


class _DebugStop(BaseException):
    """Abort the debuggee; BaseException so Spanstack try/catch cannot catch it."""


class DebugSession:
    """One debuggee run.  States: idle/running/paused/terminated/error."""

    def __init__(
        self,
        workspace: Workspace,
        path: str,
        breakpoints: list[int] | None = None,
        on_event: EventCallback | None = None,
    ) -> None:
        self.workspace = workspace
        self.path = path
        self.breakpoints = {int(line) for line in (breakpoints or [])}
        self.on_event = on_event
        self.state = "idle"
        self.paused_info: dict[str, Any] | None = None
        self.output: list[str] = []
        self.exit_code: int | None = None
        self.error_message: str | None = None
        self._thread: threading.Thread | None = None
        self._condition = threading.Condition()
        self._command: str | None = None  # continue|stepOver|stepInto|stepOut|stop
        self._pause_requested = False
        self._stopping = False
        self._step_mode: str | None = None
        self._step_depth = 0
        self._eval_request: tuple[str, threading.Event, dict[str, Any]] | None = None
        self._paused_env: Any = None
        self._paused_interpreter: Any = None
        self._target: Path | None = None

    # -- lifecycle ---------------------------------------------------------------
    def launch(self) -> None:
        target = self.workspace.resolve(self.path)
        if target.suffix == ".py":
            raise StudioError("Python debugging is PLANNED and not implemented yet", status=400)
        if target.suffix != ".spans":
            raise StudioError("only .spans files can be debugged", status=400)
        if not target.is_file():
            raise StudioError(f"no such file: {self.path!r}", status=404)
        if self.state in ("running", "paused"):
            raise StudioError("debug session already running", status=409)
        self._target = target
        self.state = "running"
        self._thread = threading.Thread(
            target=self._run, name="spanstack-studio-debugger", daemon=True
        )
        self._thread.start()

    def _run(self) -> None:
        assert self._target is not None
        try:
            run_file(
                self._target,
                debug_hook=self._hook,
                print_fn=self._capture_output,
            )
        except _DebugStop:
            self.exit_code = None
            self.state = "terminated"
            self._emit({"type": "terminated", "exit": None, "reason": "stopped"})
            return
        except (SpanstackRuntimeError, SpanstackSyntaxError) as exc:
            self.exit_code = 1
            self.error_message = str(exc)
            self.state = "error"
            self._emit({"type": "error", "message": str(exc)})
            self._emit({"type": "terminated", "exit": 1, "reason": "error"})
            return
        except Exception as exc:  # noqa: BLE001 - debuggee boundary
            self.exit_code = 1
            self.error_message = f"{type(exc).__name__}: {exc}"
            self.state = "error"
            self._emit({"type": "error", "message": self.error_message})
            self._emit({"type": "terminated", "exit": 1, "reason": "error"})
            return
        self.exit_code = 0
        self.state = "terminated"
        self._emit({"type": "terminated", "exit": 0, "reason": "completed"})

    def _capture_output(self, text: str) -> None:
        self.output.append(text)
        self._emit({"type": "output", "data": text + "\n"})

    def _emit(self, event: dict[str, Any]) -> None:
        if self.on_event is not None:
            # Subscriber errors must not kill the debuggee.
            with contextlib.suppress(Exception):
                self.on_event(event)

    # -- interpreter hook (debug thread) -------------------------------------------
    def _hook(self, node: Any, env: Any, interpreter: Any) -> None:
        if self._stopping:
            raise _DebugStop()
        span = getattr(node, "span", None)
        if span is None:
            return
        reason: str | None = None
        if (
            self._target is not None
            and Path(span.file) == self._target
            and span.line in self.breakpoints
        ):
            reason = "breakpoint"
        elif self._pause_requested:
            reason = "pause"
        elif (
            self._step_mode == "stepInto"
            or (self._step_mode == "stepOver" and interpreter.depth <= self._step_depth)
            or (self._step_mode == "stepOut" and interpreter.depth < self._step_depth)
        ):
            reason = "step"
        if reason is None:
            return
        self._pause_requested = False
        self._step_mode = None
        self._paused_env = env
        self._paused_interpreter = interpreter
        info = self._snapshot(reason, span, env, interpreter)
        with self._condition:
            self.state = "paused"
            self.paused_info = info
            self._command = None
        self._emit({"type": "stopped", **info})
        self._wait_for_command(interpreter)
        with self._condition:
            self.paused_info = None
            if self.state == "paused":
                self.state = "running"

    def _wait_for_command(self, interpreter: Any) -> None:
        while True:
            with self._condition:
                while self._command is None and self._eval_request is None:
                    self._condition.wait()
                if self._eval_request is not None:
                    request = self._eval_request
                    self._eval_request = None
                else:
                    request = None
                command = self._command
                self._command = None
            if request is not None:
                expr, done, box = request
                try:
                    box["result"] = self._evaluate_now(expr, interpreter)
                except Exception as exc:  # noqa: BLE001 - reported to the caller
                    box["error"] = f"{type(exc).__name__}: {exc}"
                done.set()
                continue
            if command == "stop" or self._stopping:
                raise _DebugStop()
            if command in ("stepOver", "stepInto", "stepOut"):
                self._step_mode = command
                self._step_depth = interpreter.depth
            return

    def _evaluate_now(self, expr: str, interpreter: Any) -> str:
        program = parse_source(expr, filename="<debug-eval>")
        if not program.body:
            raise StudioError("empty expression", status=400)
        node = program.body[0]
        expr_node = getattr(node, "expr", node)
        from spanstack_language.interpreter import _run_sync

        hook = interpreter.debug_hook
        interpreter.debug_hook = None  # breakpoints do not fire while evaluating
        try:
            value = _run_sync(interpreter.eval(expr_node, self._paused_env))
        finally:
            interpreter.debug_hook = hook
        return display(value)[:500]

    def _snapshot(self, reason: str, span: Any, env: Any, interpreter: Any) -> dict[str, Any]:
        stack: list[dict[str, Any]] = []
        for frame in reversed(interpreter.debug_frames):
            file_path = str(frame.get("current_file") or frame.get("file") or "")
            stack.append(
                {
                    "function": frame.get("function"),
                    "name": frame.get("function"),
                    "path": self._display_path(file_path),
                    "file": self._display_path(file_path),
                    "line": frame.get("current_line") or frame.get("line"),
                }
            )
        if not stack:
            stack.append(
                {
                    "function": "<module>",
                    "name": "<module>",
                    "path": self._display_path(span.file),
                    "file": self._display_path(span.file),
                    "line": span.line,
                }
            )
        return {
            "reason": reason,
            "path": self._display_path(span.file),
            "line": span.line,
            "stack": stack,
            "locals": self._locals_snapshot(env, interpreter),
        }

    def _display_path(self, file_path: str) -> str:
        try:
            resolved = Path(file_path).resolve()
        except OSError:
            return file_path
        if resolved == self.workspace.root or self.workspace.root in resolved.parents:
            return self.workspace.relative(resolved)
        return file_path

    @staticmethod
    def _locals_snapshot(env: Any, interpreter: Any) -> dict[str, str]:
        collected: dict[str, Any] = {}
        chain = []
        current = env
        while current is not None and current is not interpreter.globals:
            chain.append(current)
            current = current.parent
        for scope in reversed(chain):
            collected.update(scope.vars)
        for name, value in interpreter.globals.vars.items():
            if name not in interpreter.builtin_names and name not in collected:
                collected[name] = value
        return {name: display(value)[:200] for name, value in collected.items() if name != "super"}

    # -- controls (any thread) -------------------------------------------------------
    def set_breakpoints(self, breakpoints: list[int]) -> None:
        self.breakpoints = {int(line) for line in breakpoints}

    def _send_command(self, command: str) -> None:
        with self._condition:
            if self.state != "paused":
                raise StudioError("debug session is not paused", status=409)
            self._command = command
            # Flip state immediately so wait_paused() waits for the *next*
            # pause instead of returning the stale snapshot.
            self.state = "running"
            self.paused_info = None
            self._condition.notify_all()

    def resume(self) -> None:
        self._send_command("continue")

    def step_over(self) -> None:
        self._send_command("stepOver")

    def step_into(self) -> None:
        self._send_command("stepInto")

    def step_out(self) -> None:
        self._send_command("stepOut")

    def pause(self) -> None:
        if self.state != "running":
            raise StudioError("debug session is not running", status=409)
        self._pause_requested = True

    def stop(self) -> None:
        self._stopping = True
        with self._condition:
            if self.state == "paused":
                self._command = "stop"
                self._condition.notify_all()

    def evaluate(self, expr: str, timeout: float = 10.0) -> str:
        done = threading.Event()
        box: dict[str, Any] = {}
        with self._condition:
            if self.state != "paused":
                raise StudioError("evaluate requires a paused debug session", status=409)
            self._eval_request = (expr, done, box)
            self._condition.notify_all()
        if not done.wait(timeout):
            raise StudioError("evaluate timed out", status=500)
        if "error" in box:
            raise StudioError(str(box["error"]), status=400)
        return str(box.get("result", ""))

    def wait(self, timeout: float | None = None) -> bool:
        """Wait for the debuggee thread; True when it has finished."""
        thread = self._thread
        if thread is None:
            return True
        thread.join(timeout)
        return not thread.is_alive()

    def wait_paused(self, timeout: float = 10.0) -> dict[str, Any] | None:
        """Test/UI helper: block until paused or finished."""
        import time

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.state == "paused":
                return self.paused_info
            if self.state in ("terminated", "error", "idle"):
                return None
            time.sleep(0.01)
        return None
