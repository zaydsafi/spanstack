import base64
import io
import json
import socket
import struct
import sys
import threading
import time

import pytest
from spanstack_cli.dev import DevOrchestrator, frontend_dev_plan
from spanstack_cli.devserver import serve
from spanstack_cli.frontend import create_fullstack
from spanstack_cli.frontend_templates import create_frontend
from spanstack_cli.main import main
from spanstack_core import Application
from spanstack_frontend import FrontendConfig, load_frontend_config
from spanstack_http import TestClient


@pytest.mark.parametrize("framework", ["react", "next", "vue", "nuxt", "vanilla"])
@pytest.mark.parametrize("styling", ["tailwind", "bootstrap", "none"])
def test_create_frontend_combos(tmp_path, framework, styling):
    root = create_frontend(f"{framework}-app", tmp_path, framework=framework, styling=styling)
    package = json.loads((root / "package.json").read_text())
    deps = {**package.get("dependencies", {}), **package.get("devDependencies", {})}
    assert deps["@spanstack/client"].startswith("file:")
    assert deps["@spanstack/auth"].startswith("file:")
    assert (root / ".env.example").exists()
    assert (root / "README.md").exists()
    if styling == "tailwind":
        assert deps["tailwindcss"] == "4.3.5"
        assert deps["@tailwindcss/postcss"] == "4.3.5"
        assert (root / "postcss.config.js").exists()
    if styling == "bootstrap":
        assert deps["bootstrap"] == "5.3.9"
    # Entry files reference the SDK.
    sources = "\n".join(
        path.read_text(errors="ignore")
        for path in root.rglob("*")
        if path.is_file()
        and path.suffix in (".ts", ".tsx", ".js", ".jsx", ".vue", ".html")
        and "vendor" not in path.parts
        and "node_modules" not in path.parts
    )
    assert "@spanstack/client" in sources
    assert "@spanstack/auth" in sources
    assert "/api/posts" in sources  # protected API example


def test_create_frontend_javascript_and_env_vars(tmp_path):
    react = create_frontend("plain-react", tmp_path, framework="react", typescript=False)
    assert (react / "src" / "App.jsx").exists()
    assert "VITE_API_URL" in (react / ".env.example").read_text()
    nxt = create_frontend("plain-next", tmp_path, framework="next")
    assert "NEXT_PUBLIC_API_URL" in (nxt / ".env.example").read_text()
    nuxt = create_frontend("plain-nuxt", tmp_path, framework="nuxt")
    assert "NUXT_PUBLIC_API_URL" in (nuxt / ".env.example").read_text()


def test_vanilla_vendor_copies_sdk_when_available(tmp_path):
    root = create_frontend("plain", tmp_path, framework="vanilla")
    index = (root / "index.html").read_text()
    assert "importmap" in index
    # Global-first: English default, switcher with RTL handling.
    assert '<html lang="en" dir="ltr">' in index
    assert 'id="locale-switcher"' in index
    assert "'rtl'" in index
    # In the framework repo the SDK sources are found and vendored.
    assert (root / "vendor" / "spanstack-client" / "src" / "index.js").exists()
    assert (root / "vendor" / "spanstack-auth" / "src" / "index.js").exists()


def test_create_frontend_cli(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert (
        main(
            [
                "create",
                "frontend",
                "web",
                "--framework",
                "vue",
                "--styling",
                "tailwind",
                "--javascript",
            ]
        )
        == 0
    )
    assert (tmp_path / "web" / "src" / "App.vue").exists()
    assert "Created Spanstack vue frontend" in capsys.readouterr().out


def test_fullstack_tree_and_working_backend(tmp_path, monkeypatch):
    root = create_fullstack("shop", tmp_path, framework="react", styling="tailwind")
    assert (root / "frontend" / "package.json").exists()
    config = load_frontend_config(root)
    assert config.framework == "react"
    assert config.directory == "frontend"
    assert config.styling == "tailwind"
    assert "spanstack-auth" in (root / "pyproject.toml").read_text()
    assert "SPANSTACK_AUTH_SECRET" in (root / ".env.example").read_text()

    monkeypatch.chdir(root)
    # Another generated-project test may have imported a different
    # app.main earlier in the session; force a fresh import.
    for module_name in [name for name in sys.modules if name == "app" or name.startswith("app.")]:
        del sys.modules[module_name]
    from spanstack_cli.loader import load_app

    app = load_app("app.main:app")
    client = TestClient(app)
    assert client.get("/api/posts").status_code == 401
    registered = client.post(
        "/api/auth/register",
        json_data={"name": "Ada", "email": "ada@example.com", "password": "password123"},
    )
    assert registered.status_code == 201
    token = registered.json()["data"]["access_token"]
    posts = client.get("/api/posts", headers={"authorization": f"Bearer {token}"})
    assert posts.status_code == 200
    assert posts.json()["data"]["posts"][0]["title"] == "Welcome to Spanstack"
    assert client.get("/openapi.json").status_code == 200
    assert client.get("/docs").status_code == 200


def test_frontend_detect_and_adopt_cli(tmp_path, monkeypatch, capsys):
    frontend = tmp_path / "web"
    frontend.mkdir()
    (frontend / "package.json").write_text(
        json.dumps({"dependencies": {"next": "14.2.18", "react": "18.3.1"}})
    )
    (frontend / "yarn.lock").write_text("")
    assert main(["frontend", "detect", str(frontend)]) == 0
    out = capsys.readouterr().out
    assert "next" in out and "yarn" in out
    assert main(["frontend", "adopt", str(frontend)]) == 0
    config = load_frontend_config(tmp_path)
    assert config.framework == "next"
    assert config.directory == "web"
    assert config.package_manager == "yarn"


def test_styling_cli(tmp_path, capsys):
    (tmp_path / "package.json").write_text(
        json.dumps({"name": "x", "dependencies": {"react": "18.3.1"}})
    )
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "index.css").write_text("")
    assert main(["styling", "list"]) == 0
    assert "tailwind" in capsys.readouterr().out
    assert main(["styling", "add", "tailwind", "--dir", str(tmp_path)]) == 0
    assert (tmp_path / "postcss.config.js").exists()
    assert main(["styling", "check", "--dir", str(tmp_path)]) == 0
    assert "tailwind" in capsys.readouterr().out
    assert main(["styling", "add", "mui", "--dir", str(tmp_path)]) == 1
    assert "planned" in capsys.readouterr().err
    assert main(["styling", "remove", "tailwind", "--dir", str(tmp_path)]) == 0
    assert not (tmp_path / "postcss.config.js").exists()


def test_openapi_and_client_cli(tmp_path, monkeypatch, capsys):
    (tmp_path / "cliapi.py").write_text(
        "from spanstack_core import Application\n"
        "from spanstack_validation import Schema, String\n"
        "app = Application('cli-api', env='testing')\n"
        "schema = Schema({'title': String(required=True)})\n"
        "@app.post('/posts', name='posts.create', schema=schema)\n"
        "async def create(request):\n"
        "    return {'ok': True}\n"
    )
    monkeypatch.chdir(tmp_path)
    out_file = tmp_path / "openapi.json"
    assert main(["openapi", "--app", "cliapi:app", "-o", str(out_file)]) == 0
    document = json.loads(out_file.read_text())
    assert "/posts" in document["paths"]
    client_file = tmp_path / "client.ts"
    assert main(["generate:client", "--app", "cliapi:app", "-o", str(client_file)]) == 0
    text = client_file.read_text()
    assert "PostsCreateRequest" in text
    assert "postsCreate" in text


def test_dev_orchestrator_fake_command():
    out = io.StringIO()
    orchestrator = DevOrchestrator(out=out)
    orchestrator.add(
        "frontend",
        [sys.executable, "-c", "print('hello from frontend', flush=True)"],
    )
    orchestrator.start_all()
    assert orchestrator.wait() == 0
    deadline = time.time() + 5
    while "hello from frontend" not in out.getvalue() and time.time() < deadline:
        time.sleep(0.05)
    assert "[frontend] hello from frontend" in out.getvalue()


def test_frontend_dev_plan_actions(tmp_path):
    frontend = tmp_path / "frontend"
    frontend.mkdir()
    (frontend / "package.json").write_text(json.dumps({"dependencies": {"react": "18"}}))
    config = FrontendConfig(framework="react", directory="frontend")
    plan = frontend_dev_plan(tmp_path, config, backend_url="http://127.0.0.1:8000")
    assert plan["action"] == "missing-deps"
    assert "npm install" in plan["message"]
    (frontend / "node_modules").mkdir()
    plan = frontend_dev_plan(tmp_path, config, backend_url="http://127.0.0.1:8000")
    assert plan["action"] == "subprocess"
    assert plan["port"] == 5173
    assert plan["env"]["VITE_API_URL"] == "http://127.0.0.1:8000"
    vanilla = FrontendConfig(framework="vanilla", directory="frontend")
    assert (
        frontend_dev_plan(tmp_path, vanilla, backend_url="http://127.0.0.1:8000")["action"]
        == "static"
    )


def _masked_frame(payload: bytes, opcode: int = 0x1) -> bytes:
    mask = b"\x01\x02\x03\x04"
    masked = bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload))
    return bytes([0x80 | opcode, 0x80 | len(payload)]) + mask + masked


def test_devserver_websocket_echo_over_socket():
    app = Application("ws-dev", env="testing")

    @app.websocket("/ws")
    async def echo(ws):
        await ws.accept()
        message = await ws.receive_text()
        await ws.send_text(f"echo:{message}")
        await ws.close(1000)

    server = serve(app, host="127.0.0.1", port=0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        key = base64.b64encode(b"0123456789abcdef").decode()
        with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
            sock.sendall(
                (
                    "GET /ws HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{port}\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Key: {key}\r\n"
                    "Sec-WebSocket-Version: 13\r\n\r\n"
                ).encode()
            )
            response = b""
            while b"\r\n\r\n" not in response:
                response += sock.recv(4096)
            assert b"101" in response.split(b"\r\n")[0]
            assert b"sec-websocket-accept" in response.lower()
            sock.sendall(_masked_frame(b"hello"))
            frame = sock.recv(4096)
            assert frame[0] & 0x0F == 0x1  # text frame
            length = frame[1] & 0x7F
            assert frame[2 : 2 + length] == b"echo:hello"
            sock.sendall(_masked_frame(struct.pack(">H", 1000), opcode=0x8))
    finally:
        server.shutdown()
        server.server_close()
