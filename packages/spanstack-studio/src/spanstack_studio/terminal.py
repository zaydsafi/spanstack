# Real PTY terminal sessions for Spanstack Studio (stdlib pty, Linux).
from __future__ import annotations

import codecs
import contextlib
import fcntl
import os
import pty
import signal
import struct
import subprocess
import termios
import threading
from collections.abc import Callable
from pathlib import Path


class TerminalSession:
    """One shell process attached to a pseudo-terminal.

    Output is decoded incrementally and delivered to ``on_output`` from a
    reader thread; ``on_exit(code)`` fires once when the shell exits.
    ``kill()`` terminates the whole process group (used on disconnect).
    """

    def __init__(
        self,
        cwd: Path | str,
        shell: str | None = None,
        on_output: Callable[[str], None] | None = None,
        on_exit: Callable[[int], None] | None = None,
        cols: int = 80,
        rows: int = 24,
    ) -> None:
        self.cwd = Path(cwd)
        self.shell = shell or os.environ.get("SHELL") or "/bin/sh"
        self.on_output = on_output
        self.on_exit = on_exit
        self._master, slave = pty.openpty()
        self._set_winsize(cols, rows)
        env = {**os.environ, "TERM": "xterm-256color", "COLUMNS": str(cols), "LINES": str(rows)}
        try:
            self._process = subprocess.Popen(
                [self.shell],
                stdin=slave,
                stdout=slave,
                stderr=slave,
                cwd=str(self.cwd),
                env=env,
                start_new_session=True,
                close_fds=True,
                # Controlling terminal for job control; the callable
                # only issues one ioctl in the child.
                preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0),
            )
        finally:
            os.close(slave)
        self._closed = False
        self._exit_code: int | None = None
        self._reader = threading.Thread(
            target=self._read_loop, name="spanstack-studio-terminal", daemon=True
        )
        self._reader.start()

    @property
    def pid(self) -> int:
        return self._process.pid

    @property
    def exit_code(self) -> int | None:
        return self._exit_code

    @property
    def alive(self) -> bool:
        return self._process.poll() is None

    def _set_winsize(self, cols: int, rows: int) -> None:
        packed = struct.pack("HHHH", max(1, rows), max(1, cols), 0, 0)
        with contextlib.suppress(OSError):
            fcntl.ioctl(self._master, termios.TIOCSWINSZ, packed)

    def resize(self, cols: int, rows: int) -> None:
        self._set_winsize(int(cols), int(rows))

    def write(self, data: str) -> None:
        if self._closed:
            return
        with contextlib.suppress(OSError):
            os.write(self._master, data.encode("utf-8"))

    def _read_loop(self) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        try:
            while True:
                try:
                    chunk = os.read(self._master, 65536)
                except OSError:
                    break
                if not chunk:
                    break
                text = decoder.decode(chunk)
                if text and self.on_output is not None:
                    with contextlib.suppress(Exception):
                        self.on_output(text)
        finally:
            tail = decoder.decode(b"", final=True)
            if tail and self.on_output is not None:
                with contextlib.suppress(Exception):
                    self.on_output(tail)
            self._exit_code = self._process.wait()
            if self.on_exit is not None:
                with contextlib.suppress(Exception):
                    self.on_exit(self._exit_code)

    def kill(self) -> None:
        """Terminate the shell's process group; safe to call repeatedly."""
        if self.alive:
            with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
                os.killpg(os.getpgid(self._process.pid), signal.SIGHUP)
            try:
                self._process.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
                    os.killpg(os.getpgid(self._process.pid), signal.SIGKILL)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    self._process.wait(timeout=2.0)
        self.close()

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            with contextlib.suppress(OSError):
                os.close(self._master)
