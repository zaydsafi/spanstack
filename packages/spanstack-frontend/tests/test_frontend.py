import asyncio
import http.server
import json
import threading

import pytest
from spanstack_core import Application
from spanstack_frontend import (
    DevProxy,
    FrontendConfig,
    StylingError,
    add_styling,
    check_styling,
    compatibility_matrix,
    detect_frontend,
    get_adapter,
    list_styling,
    load_frontend_config,
    mount_frontend,
    remove_styling,
    resolve_static_file,
    write_frontend_config,
)
from spanstack_http import TestClient


def write_package_json(root, deps=None, dev_deps=None):
    root.mkdir(parents=True, exist_ok=True)
    data = {
        "name": "fixture",
        "version": "0.1.0",
        "dependencies": deps or {},
        "devDependencies": dev_deps or {},
    }
    (root / "package.json").write_text(json.dumps(data, indent=2))
    return data


# -- adapters / detection ------------------------------------------------------


def test_adapter_registry_statuses():
    assert get_adapter("react").status == "template"
    assert get_adapter("nextjs").name == "next"
    assert get_adapter("angular").status == "planned"
    assert get_adapter("angular").dev_command is None  # no fake commands
    assert get_adapter("nope") is None
    matrix = {row["name"]: row for row in compatibility_matrix()}
    for name in ("react", "next", "vue", "nuxt", "vanilla"):
        assert matrix[name]["generator"] is True
    for name in ("angular", "svelte", "sveltekit", "solid", "astro", "remix", "qwik", "htmx"):
        assert matrix[name]["status"] == "planned"
    assert matrix["react"]["api_url_env"] == "VITE_API_URL"
    assert matrix["next"]["default_port"] == 3000


@pytest.mark.parametrize(
    ("deps", "expected"),
    [
        ({"next": "14", "react": "18"}, "next"),
        ({"nuxt": "3", "vue": "3"}, "nuxt"),
        ({"react": "18"}, "react"),
        ({"vue": "3"}, "vue"),
        ({"@angular/core": "17"}, "angular"),
        ({"@sveltejs/kit": "2", "svelte": "5"}, "sveltekit"),
        ({"svelte": "5"}, "svelte"),
    ],
)
def test_detect_framework(tmp_path, deps, expected):
    write_package_json(tmp_path, deps)
    detection = detect_frontend(tmp_path)
    assert detection.framework == expected


def test_detect_styling_and_package_manager(tmp_path):
    write_package_json(tmp_path, {"react": "18", "bootstrap": "5"}, {"tailwindcss": "3"})
    (tmp_path / "pnpm-lock.yaml").write_text("")
    detection = detect_frontend(tmp_path)
    assert detection.styling == ["tailwind", "bootstrap"]
    assert detection.package_manager == "pnpm"
    assert not detection.has_node_modules


def test_detect_vanilla(tmp_path):
    (tmp_path / "index.html").write_text("<html></html>")
    assert detect_frontend(tmp_path).framework == "vanilla"


# -- config --------------------------------------------------------------------


def test_spanstack_toml_frontend_roundtrip(tmp_path):
    (tmp_path / "spanstack.toml").write_text('[project]\nname = "demo"\n\n[server]\nport = 8000\n')
    config = FrontendConfig(framework="react", directory="frontend", styling="tailwind", port=5173)
    write_frontend_config(tmp_path, config)
    loaded = load_frontend_config(tmp_path)
    assert loaded.framework == "react"
    assert loaded.styling == "tailwind"
    assert loaded.port == 5173
    text = (tmp_path / "spanstack.toml").read_text()
    assert "[project]" in text and "[frontend]" in text  # other sections preserved


# -- static serving --------------------------------------------------------------


def make_dist(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>spa</html>")
    (dist / "assets" / "app-a1b2c3d4.js").write_text("console.log(1)")
    (dist / "robots.txt").write_text("User-agent: *")
    (tmp_path / "secret.txt").write_text("secret")
    return dist


def test_mount_frontend_spa_and_cache_headers(tmp_path):
    dist = make_dist(tmp_path)
    app = Application("spa", env="testing")

    @app.get("/api/ping")
    async def ping():
        return {"ok": True}

    mount_frontend(app, dist)
    client = TestClient(app)
    index = client.get("/")
    assert index.status_code == 200
    assert "spa" in index.text
    assert index.headers.get("cache-control") == "no-cache"
    asset = client.get("/assets/app-a1b2c3d4.js")
    assert asset.status_code == 200
    assert "immutable" in asset.headers.get("cache-control")
    # SPA fallback for client-side routes, but not for /api or assets.
    assert "spa" in client.get("/dashboard/settings").text
    assert client.get("/api/unknown").status_code == 404
    assert client.get("/assets/missing.js").status_code == 404
    assert client.get("/api/ping").json() == {"ok": True}
    assert client.get("/robots.txt").status_code == 200


def test_static_traversal_protection(tmp_path):
    dist = make_dist(tmp_path)
    assert resolve_static_file(dist, "/../secret.txt") is None
    assert resolve_static_file(dist, "/assets/../../secret.txt") is None
    assert resolve_static_file(dist, "/index.html") is not None


# -- dev proxy -------------------------------------------------------------------


def test_dev_proxy_forwards_api():
    class Backend(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = json.dumps({"path": self.path}).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Backend)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        proxy = DevProxy(f"http://127.0.0.1:{server.server_address[1]}")
        client = TestClient(proxy)
        response = client.get("/api/posts?limit=2")
        assert response.status_code == 200
        assert response.json() == {"path": "/api/posts?limit=2"}
        assert client.get("/other").status_code == 404
    finally:
        server.shutdown()


def test_dev_proxy_websocket_limitation_is_explicit():
    proxy = DevProxy("http://127.0.0.1:8000")
    sent = []

    async def receive():
        return {"type": "websocket.connect"}

    async def send(message):
        sent.append(message)

    asyncio.run(proxy({"type": "websocket", "path": "/ws", "headers": []}, receive, send))
    assert sent[0]["type"] == "websocket.close"
    assert sent[0]["code"] == 1011


# -- styling ---------------------------------------------------------------------


def make_frontend_fixture(tmp_path):
    write_package_json(tmp_path, {"react": "18.3.1"})
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "index.css").write_text("body { margin: 0; }\n")
    (tmp_path / "src" / "main.jsx").write_text("import './index.css';\n")
    return tmp_path


def test_styling_list_and_planned_refusal(tmp_path):
    options = {o["name"]: o["status"] for o in list_styling()}
    assert options["tailwind"] == "supported"
    assert options["bootstrap"] == "supported"
    assert options["mui"] == "planned"
    with pytest.raises(StylingError, match="planned"):
        add_styling(tmp_path, "mui")
    with pytest.raises(StylingError, match="Unknown"):
        add_styling(tmp_path, "nope")


def test_tailwind_add_idempotent_and_remove(tmp_path):
    make_frontend_fixture(tmp_path)
    result = add_styling(tmp_path, "tailwind")
    assert result.changed
    package = json.loads((tmp_path / "package.json").read_text())
    assert package["devDependencies"]["tailwindcss"] == "4.3.5"
    assert package["devDependencies"]["@tailwindcss/postcss"] == "4.3.5"
    assert not (tmp_path / "tailwind.config.js").exists()  # v4 is CSS-first
    assert "@tailwindcss/postcss" in (tmp_path / "postcss.config.js").read_text()
    css = (tmp_path / "src" / "index.css").read_text()
    assert css.startswith('@import "tailwindcss";')
    assert "--color-spanstack-indigo" in css
    assert "body { margin: 0; }" in css
    # Idempotent.
    assert add_styling(tmp_path, "tailwind").changed == []
    report = check_styling(tmp_path)
    assert report["tailwind"]["installed"] and report["tailwind"]["config"]
    # Remove restores.
    removed = remove_styling(tmp_path, "tailwind")
    assert removed.changed
    package = json.loads((tmp_path / "package.json").read_text())
    assert "tailwindcss" not in package.get("devDependencies", {})
    assert not (tmp_path / "postcss.config.js").exists()
    assert "tailwindcss" not in (tmp_path / "src" / "index.css").read_text()
    assert "body { margin: 0; }" in (tmp_path / "src" / "index.css").read_text()
    assert remove_styling(tmp_path, "tailwind").changed == []


def test_bootstrap_add_conflict_warning_and_remove(tmp_path):
    make_frontend_fixture(tmp_path)
    add_styling(tmp_path, "tailwind")
    result = add_styling(tmp_path, "bootstrap")
    assert any("warning" in w for w in result.warnings)
    package = json.loads((tmp_path / "package.json").read_text())
    assert package["dependencies"]["bootstrap"] == "5.3.9"
    assert "bootstrap/dist/css" in (tmp_path / "src" / "index.css").read_text()
    assert check_styling(tmp_path)["conflict"] is True
    remove_styling(tmp_path, "bootstrap")
    assert "bootstrap" not in json.loads((tmp_path / "package.json").read_text())["dependencies"]
    assert "bootstrap/dist/css" not in (tmp_path / "src" / "index.css").read_text()


def test_styling_dry_run_changes_nothing(tmp_path):
    make_frontend_fixture(tmp_path)
    result = add_styling(tmp_path, "tailwind", dry_run=True)
    assert result.changed
    assert not (tmp_path / "postcss.config.js").exists()
    package = json.loads((tmp_path / "package.json").read_text())
    assert "tailwindcss" not in package.get("devDependencies", {})
