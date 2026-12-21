# Studio /api/marketplace/* contract (Milestone 12).
from pathlib import Path

import pytest
from spanstack_http import TestClient
from spanstack_studio import create_studio_app

pytest.importorskip("spanstack_registry")
pytest.importorskip("spanstack_plugins")

from spanstack_registry import RegistryClient  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
HELLO = REPO / "examples" / "plugins" / "hello-world"
TOKEN = "test-token"
HEADERS = {"x-studio-token": TOKEN}


@pytest.fixture()
def client(tmp_path):
    registry = tmp_path / "registry"
    RegistryClient(registry).publish(HELLO)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    app = create_studio_app(
        workspace,
        token=TOKEN,
        config_dir=tmp_path / "config",
        watch_interval=None,
        marketplace_registry=registry,
    )
    yield TestClient(app), app, workspace
    app.state["studio"].close()


def test_marketplace_requires_token(client):
    http, _app, _workspace = client
    assert http.get("/api/marketplace/browse").status_code == 401
    assert http.get("/api/marketplace/installed").status_code == 401
    denied = http.post("/api/marketplace/install", json_data={"name": "hello-world"})
    assert denied.status_code == 401
    info = http.get("/api/marketplace/info", headers=HEADERS).json()
    assert info["available"] is True
    assert info["hosted_public_registry"] == "PLANNED"


def test_browse_search_detail_install_installed_updates(client):
    http, _app, workspace = client
    browse = http.get("/api/marketplace/browse", headers=HEADERS).json()
    assert [p["name"] for p in browse["packages"]] == ["hello-world"]
    assert browse["categories"] and browse["trending"]
    search = http.get("/api/marketplace/search?q=hello", headers=HEADERS).json()
    assert [p["name"] for p in search["packages"]] == ["hello-world"]
    assert http.get("/api/marketplace/search?q=nope", headers=HEADERS).json()["packages"] == []

    detail = http.get("/api/marketplace/packages/hello-world", headers=HEADERS).json()
    assert detail["package"]["latest"]["version"] == "1.0.0"
    assert "hello-world" in detail["package"]["readme_html"]
    assert http.get("/api/marketplace/packages/ghost", headers=HEADERS).status_code == 404
    assert http.get("/api/marketplace/packages/..%2Fevil", headers=HEADERS).status_code in (
        404,
        422,
    )

    installed = http.post(
        "/api/marketplace/install",
        json_data={"name": "hello-world", "enable": True},
        headers=HEADERS,
    )
    assert installed.status_code == 201, installed.text
    assert installed.json()["installed"] == {"hello-world": "1.0.0"}
    # Workspace-confined install + lockfile.
    assert (workspace / "plugins" / "hello-world" / "plugin.py").is_file()
    assert (workspace / "spanstack-lock.json").is_file()

    listing = http.get("/api/marketplace/installed", headers=HEADERS).json()["packages"]
    assert [p["name"] for p in listing] == ["hello-world"]
    assert http.get("/api/marketplace/updates", headers=HEADERS).json()["updates"] == []

    review = http.post(
        "/api/marketplace/packages/hello-world/reviews",
        json_data={"user": "salahuddin", "rating": 5, "text": "works"},
        headers=HEADERS,
    )
    assert review.status_code == 201, review.text
    detail = http.get("/api/marketplace/packages/hello-world", headers=HEADERS).json()
    assert detail["package"]["rating"] == 5.0


def test_marketplace_ui_assets_served(client):
    http, _app, _workspace = client
    index = http.get("/")
    assert 'id="marketplace-area"' in index.text
    assert 'data-view="marketplace"' in index.text
    marketplace_js = http.get("/static/marketplace.js")
    assert marketplace_js.status_code == 200
    assert "/api/marketplace/browse" in marketplace_js.text
    assert "/api/marketplace/install" in marketplace_js.text
    app_js = http.get("/static/app.js")
    assert "marketplace.js" in app_js.text
