# Studio HTTP API contract + websocket endpoints (ASGI harness).
import asyncio
import json
import sys
import time

import pytest
from spanstack_http import TestClient
from spanstack_studio import create_studio_app
from spanstack_studio.app import __version__

TOKEN = "test-token"
HEADERS = {"x-studio-token": TOKEN}


@pytest.fixture()
def client(tmp_path):
    (tmp_path / "main.spans").write_text("function main() {\n    print(1)\n}\n", encoding="utf-8")
    app = create_studio_app(tmp_path, token=TOKEN, config_dir=tmp_path / "config")
    yield TestClient(app), app, tmp_path
    app.state["studio"].close()


def test_auth_required_and_info(client):
    http, app, tmp_path = client
    assert app.state["studio_token"] == TOKEN
    response = http.get("/api/studio/info")
    assert response.status_code == 401
    assert response.json() == {"error": "unauthorized"}
    assert http.get("/api/studio/info", headers={"x-studio-token": "wrong"}).status_code == 401
    info = http.get("/api/studio/info", headers=HEADERS).json()
    assert info == {
        "name": "Spanstack Studio",
        "workspace": str(tmp_path),
        "version": __version__,
        "token_required": True,
    }
    assert http.get(f"/api/studio/info?token={TOKEN}").status_code == 200
    index = http.get("/")
    assert index.status_code == 200
    assert "Spanstack Studio" in index.text
    assert http.get("/static/../app.py").status_code == 404


def test_files_search_settings_logs_api(client):
    http, _app, tmp_path = client
    tree = http.get("/api/files/tree", headers=HEADERS).json()
    assert "main.spans" in {entry["path"] for entry in tree["entries"]}
    read = http.get("/api/files/read?path=main.spans", headers=HEADERS).json()
    assert read["language"] == "spanstack" and read["binary"] is False
    escape = http.get("/api/files/read?path=../secret", headers=HEADERS)
    assert escape.status_code == 400 and "error" in escape.json()

    created = http.post(
        "/api/files/create",
        json_data={"path": "notes/a.txt", "content": "hello hello"},
        headers=HEADERS,
    )
    assert created.json() == {"ok": True, "path": "notes/a.txt"}
    http.post(
        "/api/files/write",
        json_data={"path": "notes/a.txt", "content": "hello world"},
        headers=HEADERS,
    )
    search = http.get("/api/search?q=hello", headers=HEADERS).json()
    assert len(search["matches"]) == 1
    replaced = http.post(
        "/api/search/replace",
        json_data={"q": "hello", "replacement": "bye", "dry_run": True},
        headers=HEADERS,
    ).json()
    assert replaced["replacements"] == 1 and replaced["preview"]
    http.post(
        "/api/search/replace",
        json_data={"q": "hello", "replacement": "bye"},
        headers=HEADERS,
    )
    assert (tmp_path / "notes" / "a.txt").read_text() == "bye world"
    assert http.post("/api/search/undo", json_data={}, headers=HEADERS).json()["ok"]
    assert (tmp_path / "notes" / "a.txt").read_text() == "hello world"

    http.post(
        "/api/files/rename",
        json_data={"from": "notes/a.txt", "to": "notes/b.txt"},
        headers=HEADERS,
    )
    http.post("/api/files/delete", json_data={"path": "notes/b.txt"}, headers=HEADERS)
    assert not (tmp_path / "notes" / "b.txt").exists()

    put = http.put(
        "/api/settings", json_data={"settings": {"theme": "dark"}}, headers=HEADERS
    ).json()
    assert put == {"settings": {"theme": "dark"}}
    assert http.get("/api/settings", headers=HEADERS).json() == put

    http.post(
        "/api/logs",
        json_data={"level": "error", "source": "ui", "message": "ui boom"},
        headers=HEADERS,
    )
    logs = http.get("/api/logs?level=error&q=boom", headers=HEADERS).json()["logs"]
    assert logs[0]["message"] == "ui boom"


def test_editor_and_git_and_tasks_api(client):
    http, _app, _tmp_path = client
    diagnostics = http.post(
        "/api/editor/diagnostics",
        json_data={"path": "bad.py", "content": "def broken(:\n"},
        headers=HEADERS,
    ).json()["diagnostics"]
    assert diagnostics[0]["source"] == "python"

    symbols = http.get("/api/editor/symbols?path=main.spans", headers=HEADERS).json()
    assert symbols["symbols"][0]["name"] == "main"

    completion = http.post(
        "/api/editor/completion",
        json_data={"path": "main.spans", "content": "pri", "line": 1, "column": 4},
        headers=HEADERS,
    ).json()["items"]
    assert "print" in {item["label"] for item in completion}

    hover = http.post(
        "/api/editor/hover",
        json_data={"path": "main.spans", "content": "print(1)", "line": 1, "column": 3},
        headers=HEADERS,
    ).json()
    assert "print" in hover["contents"]

    definition = http.post(
        "/api/editor/definition",
        json_data={
            "path": "main.spans",
            "content": "function main() {}\nmain()",
            "line": 2,
            "column": 2,
        },
        headers=HEADERS,
    ).json()["locations"]
    assert definition[0]["line"] == 1

    formatted = http.post(
        "/api/editor/format",
        json_data={"path": "a.json", "content": '{"a":1}'},
        headers=HEADERS,
    ).json()
    assert formatted["changed"] is True

    git_status = http.get("/api/git/status", headers=HEADERS)
    assert git_status.status_code == 409  # tmp workspace is not a repo

    task = http.post(
        "/api/tasks/run",
        json_data={"argv": [sys.executable, "-c", "print('task api')"]},
        headers=HEADERS,
    )
    assert task.status_code == 201
    task_id = task.json()["id"]
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        current = http.get(f"/api/tasks/{task_id}", headers=HEADERS).json()
        if current["status"] != "running":
            break
        time.sleep(0.02)
    assert current["status"] == "exited"
    assert "task api" in current["output"]
    assert http.get("/api/tasks", headers=HEADERS).json()["tasks"]


def run_ws(app, path, incoming, headers=None):
    """Drive the ASGI app with a websocket scope; return sent messages."""
    queue = asyncio.Queue()
    for message in incoming:
        queue.put_nowait(message)
    sent = []
    path_only, _, query = path.partition("?")
    scope = {
        "type": "websocket",
        "path": path_only,
        "query_string": query.encode(),
        "headers": [(k.encode(), v.encode()) for k, v in (headers or {}).items()],
        "client": ("testclient", 50000),
        "server": ("testserver", 80),
    }

    async def receive():
        return await queue.get()

    async def send(message):
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    return sent


def test_websocket_auth_and_events(client):
    _http, app, _tmp_path = client
    sent = run_ws(app, "/ws/events", [{"type": "websocket.connect"}])
    assert sent[0]["type"] == "websocket.close" and sent[0]["code"] == 1008

    async def scenario():
        queue = asyncio.Queue()
        queue.put_nowait({"type": "websocket.connect"})
        sent = []
        scope = {
            "type": "websocket",
            "path": "/ws/events",
            "query_string": f"token={TOKEN}".encode(),
            "headers": [],
            "client": ("testclient", 50000),
            "server": ("testserver", 80),
        }

        async def receive():
            return await queue.get()

        async def send(message):
            sent.append(message)

        task = asyncio.create_task(app(scope, receive, send))
        await asyncio.sleep(0.1)
        app.state["studio"].logs.info("test", "event hello")
        await asyncio.sleep(0.1)
        queue.put_nowait({"type": "websocket.disconnect", "code": 1000})
        await asyncio.wait_for(task, timeout=5)
        return sent

    sent = asyncio.run(scenario())
    payloads = [json.loads(m["text"]) for m in sent if m["type"] == "websocket.send"]
    assert {"type": "log", "log": payloads[0]["log"]} == payloads[0]
    assert payloads[0]["log"]["message"] == "event hello"


def test_websocket_terminal_and_debug(client):
    _http, app, _tmp_path = client

    async def terminal_scenario():
        queue = asyncio.Queue()
        queue.put_nowait({"type": "websocket.connect"})
        queue.put_nowait(
            {
                "type": "websocket.receive",
                "text": json.dumps({"type": "input", "data": "echo ws-terminal\n"}),
            }
        )
        sent = []
        scope = {
            "type": "websocket",
            "path": "/ws/terminal",
            "query_string": f"token={TOKEN}".encode(),
            "headers": [],
            "client": ("testclient", 50000),
            "server": ("testserver", 80),
        }

        async def receive():
            return await queue.get()

        async def send(message):
            sent.append(message)

        task = asyncio.create_task(app(scope, receive, send))
        deadline = asyncio.get_running_loop().time() + 5
        while asyncio.get_running_loop().time() < deadline:
            texts = [m.get("text", "") for m in sent]
            if any("ws-terminal" in text for text in texts):
                break
            await asyncio.sleep(0.02)
        queue.put_nowait({"type": "websocket.disconnect", "code": 1000})
        await asyncio.wait_for(task, timeout=5)
        return sent

    sent = asyncio.run(terminal_scenario())
    payloads = [json.loads(m["text"]) for m in sent if m["type"] == "websocket.send"]
    assert any(
        payload["type"] == "output" and "ws-terminal" in payload["data"] for payload in payloads
    )

    async def debug_scenario():
        queue = asyncio.Queue()
        queue.put_nowait({"type": "websocket.connect"})
        sent = []
        scope = {
            "type": "websocket",
            "path": "/ws/debug",
            "query_string": f"token={TOKEN}".encode(),
            "headers": [],
            "client": ("testclient", 50000),
            "server": ("testserver", 80),
        }

        async def receive():
            return await queue.get()

        async def send(message):
            sent.append(message)

        def payloads():
            return [json.loads(m["text"]) for m in sent if m["type"] == "websocket.send"]

        async def wait_for(kind):
            deadline = asyncio.get_running_loop().time() + 5
            while asyncio.get_running_loop().time() < deadline:
                for payload in payloads():
                    if payload["type"] == kind:
                        return payload
                await asyncio.sleep(0.02)
            raise AssertionError(f"no {kind} message in {payloads()}")

        task = asyncio.create_task(app(scope, receive, send))
        queue.put_nowait(
            {
                "type": "websocket.receive",
                "text": json.dumps({"type": "launch", "path": "main.spans", "breakpoints": [2]}),
            }
        )
        stopped = await wait_for("stopped")
        assert stopped["line"] == 2 and stopped["reason"] == "breakpoint"
        queue.put_nowait(
            {
                "type": "websocket.receive",
                "text": json.dumps({"type": "evaluate", "expr": "1 + 1"}),
            }
        )
        evaluated = await wait_for("evaluateResult")
        assert evaluated["result"] == "2"
        queue.put_nowait({"type": "websocket.receive", "text": json.dumps({"type": "continue"})})
        terminated = await wait_for("terminated")
        assert terminated["exit"] == 0
        queue.put_nowait({"type": "websocket.disconnect", "code": 1000})
        await asyncio.wait_for(task, timeout=5)
        return payloads()

    payloads = asyncio.run(debug_scenario())
    assert any(p["type"] == "output" and p["data"] == "1\n" for p in payloads)


def test_static_ui_serving(tmp_path, monkeypatch):
    import spanstack_studio.app as studio_app

    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<h1>Real UI</h1>", encoding="utf-8")
    (static / "app.js").write_text("console.log(1)", encoding="utf-8")
    monkeypatch.setattr(studio_app, "STATIC_DIR", static)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    app = create_studio_app(workspace, token=TOKEN, config_dir=tmp_path / "config")
    try:
        http = TestClient(app)
        assert "Real UI" in http.get("/").text
        script = http.get("/static/app.js")
        assert script.status_code == 200
        assert "javascript" in script.headers.get("content-type", "")
        assert http.get("/static/%2e%2e/app.py").status_code == 404
    finally:
        app.state["studio"].close()
