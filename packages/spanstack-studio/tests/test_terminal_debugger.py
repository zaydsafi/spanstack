# PTY terminal, .spans debugger, log store and file watcher.
import threading
import time

import pytest
from spanstack_studio import (
    DebugSession,
    FileWatcher,
    LogStore,
    StudioError,
    TerminalSession,
    Workspace,
)

MAIN_Spanstack = """function add(a, b) {
    let total = a + b
    return total
}
function main() {
    let x = 40
    let y = add(x, 2)
    print(y)
}
"""


def test_terminal_pty_echo_resize_kill(tmp_path):
    output = []
    exited = threading.Event()
    session = TerminalSession(
        tmp_path,
        shell="/bin/sh",
        on_output=output.append,
        on_exit=lambda code: exited.set(),
    )
    try:
        session.resize(100, 40)
        session.write("echo hello-terminal\n")
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and "hello-terminal" not in "".join(output):
            time.sleep(0.02)
        assert "hello-terminal" in "".join(output)
        assert session.alive
    finally:
        session.kill()
    assert exited.wait(5)
    assert not session.alive


def test_debugger_breakpoint_locals_step_evaluate(tmp_path):
    (tmp_path / "main.spans").write_text(MAIN_Spanstack, encoding="utf-8")
    events = []
    session = DebugSession(
        Workspace(tmp_path), "main.spans", breakpoints=[2], on_event=events.append
    )
    session.launch()
    info = session.wait_paused(5)
    assert info is not None
    assert info["reason"] == "breakpoint"
    assert info["path"] == "main.spans" and info["line"] == 2
    assert info["stack"][0]["function"] == "add"
    assert info["stack"][1]["function"] == "main"
    assert info["locals"]["a"] == "40" and info["locals"]["b"] == "2"
    assert session.evaluate("a + b") == "42"

    session.step_over()
    info = session.wait_paused(5)
    assert info["line"] == 3
    assert info["locals"]["total"] == "42"
    assert session.evaluate("total * 2") == "84"

    session.step_out()
    info = session.wait_paused(5)
    assert info["line"] == 8
    assert info["locals"]["y"] == "42"

    session.resume()
    assert session.wait(5)
    assert session.state == "terminated"
    assert session.exit_code == 0
    assert session.output == ["42"]
    assert [event["type"] for event in events][-2:] == ["output", "terminated"]


def test_debugger_step_into_pause_stop_and_python_planned(tmp_path):
    (tmp_path / "main.spans").write_text(MAIN_Spanstack, encoding="utf-8")
    (tmp_path / "script.py").write_text("print(1)\n", encoding="utf-8")
    workspace = Workspace(tmp_path)
    with pytest.raises(StudioError, match="PLANNED"):
        DebugSession(workspace, "script.py").launch()

    session = DebugSession(workspace, "main.spans", breakpoints=[7])
    session.launch()
    info = session.wait_paused(5)
    assert info["line"] == 7
    session.step_into()
    info = session.wait_paused(5)
    assert info["stack"][0]["function"] == "add"
    session.stop()
    assert session.wait(5)
    assert session.state == "terminated"
    assert session.exit_code is None


def test_log_store_filter_and_cap():
    store = LogStore(max_entries=3)
    store.append("info", "studio", "started")
    store.append("error", "git", "boom happened")
    store.append("warning", "git", "careful")
    store.append("info", "task:1", "done")
    assert len(store) == 3
    assert [e["message"] for e in store.query(level="error")] == ["boom happened"]
    assert [e["message"] for e in store.query(source="git")] == ["boom happened", "careful"]
    assert [e["message"] for e in store.query(q="BOOM")] == ["boom happened"]
    seen = []
    store.subscribe(seen.append)
    store.info("studio", "again")
    assert seen[0]["message"] == "again"


def test_watcher_poll_once_events(tmp_path):
    events = []
    watcher = FileWatcher(Workspace(tmp_path), on_event=events.append, interval=0.05)
    watcher.poll_once()  # baseline
    events.clear()
    (tmp_path / "new.txt").write_text("one", encoding="utf-8")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "ignored.txt").write_text("x", encoding="utf-8")
    created = watcher.poll_once()
    assert created == [{"type": "file", "event": "created", "path": "new.txt"}]
    (tmp_path / "new.txt").write_text("one two three", encoding="utf-8")
    assert watcher.poll_once()[0]["event"] == "modified"
    (tmp_path / "new.txt").unlink()
    assert watcher.poll_once()[0]["event"] == "deleted"
    assert len(events) == 3


def test_debugger_pause_running_program(tmp_path):
    (tmp_path / "loop.spans").write_text(
        "function main() {\n    while true {\n        let tick = 1\n    }\n}\n",
        encoding="utf-8",
    )
    session = DebugSession(Workspace(tmp_path), "loop.spans")
    session.launch()
    session.pause()
    info = session.wait_paused(5)
    assert info is not None and info["reason"] == "pause"
    session.stop()
    assert session.wait(5)
