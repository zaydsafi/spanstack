# Studio /api/visual/* contract (Milestone 8 backend).
import base64
import io
import zipfile

import pytest
from spanstack_http import TestClient
from spanstack_studio import create_studio_app

TOKEN = "visual-test-token"
HEADERS = {"x-studio-token": TOKEN}
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


@pytest.fixture()
def client(tmp_path):
    app = create_studio_app(
        tmp_path, token=TOKEN, config_dir=tmp_path / "config", watch_interval=None
    )
    yield TestClient(app), app, tmp_path
    app.state["studio"].close()


def test_visual_requires_token(client):
    http, _app, _tmp = client
    assert http.get("/api/visual/components").status_code == 401
    assert http.get("/api/visual/projects").status_code == 401


def test_components_library(client):
    http, _app, _tmp = client
    data = http.get("/api/visual/components", headers=HEADERS).json()
    types = {entry["type"] for entry in data["components"]}
    assert {"section", "heading", "form", "stat", "chart"} <= types
    assert {block["id"] for block in data["blocks"]} >= {"hero", "login"}
    assert {theme["name"] for theme in data["themes"]} >= {"spanstack-dark", "spanstack-light"}


def test_project_lifecycle_patch_history_generate(client):
    http, _app, tmp_path = client
    created = http.post(
        "/api/visual/projects",
        json_data={"name": "My Site", "template": "landing"},
        headers=HEADERS,
    )
    assert created.status_code == 201
    project = created.json()["project"]
    assert project["id"] == "my-site"
    listing = http.get("/api/visual/projects", headers=HEADERS).json()
    assert listing["projects"][0]["id"] == "my-site"
    fetched = http.get("/api/visual/projects/my-site", headers=HEADERS).json()
    assert fetched["project"]["name"] == "My Site"

    page = http.post(
        "/api/visual/projects/my-site/pages", json_data={"name": "About"}, headers=HEADERS
    ).json()["project"]
    assert page["pages"][-1]["route"] == "/about"
    page = http.put(
        "/api/visual/projects/my-site/pages/about", json_data={"name": "About Us"}, headers=HEADERS
    ).json()["project"]
    assert page["pages"][-1]["name"] == "About Us"

    root_id = page["pages"][0]["root"]["id"]
    patched = http.post(
        "/api/visual/projects/my-site/patch",
        json_data={
            "pageId": "home",
            "op": {
                "kind": "add",
                "parentId": root_id,
                "node": {
                    "id": "badge-1",
                    "type": "badge",
                    "props": {"text": "Patched"},
                    "children": [],
                },
            },
        },
        headers=HEADERS,
    ).json()["project"]
    assert "Patched" in str(patched)

    history = http.get("/api/visual/projects/my-site/history", headers=HEADERS).json()["history"]
    assert history
    snapshot = http.post(
        "/api/visual/projects/my-site/history", json_data={"name": "checkpoint"}, headers=HEADERS
    )
    assert snapshot.status_code == 201
    version = snapshot.json()["snapshot"]["version"]
    restored = http.post(
        f"/api/visual/projects/my-site/history/{version}/restore", json_data={}, headers=HEADERS
    ).json()["project"]
    assert restored["id"] == "my-site"

    generated = http.post(
        "/api/visual/projects/my-site/generate",
        json_data={"target": "html", "outputDir": "site"},
        headers=HEADERS,
    ).json()["report"]
    assert "index.html" in generated["written"]
    assert (tmp_path / "site/index.html").is_file()

    themed = http.post(
        "/api/visual/projects/my-site/theme", json_data={"theme": "ocean"}, headers=HEADERS
    ).json()["project"]
    assert themed["theme"]["name"] == "ocean"

    deleted_page = http.delete("/api/visual/projects/my-site/pages/about", headers=HEADERS).json()[
        "project"
    ]
    assert len(deleted_page["pages"]) == 1
    assert http.delete("/api/visual/projects/my-site", headers=HEADERS).json()["ok"]
    assert http.get("/api/visual/projects/my-site", headers=HEADERS).status_code == 404


def test_export_import_and_assets(client):
    http, _app, _tmp = client
    http.post("/api/visual/projects", json_data={"name": "Exported"}, headers=HEADERS)
    exported = http.get("/api/visual/projects/exported/export", headers=HEADERS)
    assert exported.status_code == 200
    assert exported.headers.get("content-type") == "application/zip"
    with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
        assert "project.json" in archive.namelist()

    imported = http.post(
        "/api/visual/import",
        content=exported.content,
        headers={**HEADERS, "content-type": "application/zip"},
    )
    assert imported.status_code == 201
    assert imported.json()["project"]["id"] == "exported-2"

    as_json = http.get("/api/visual/projects/exported", headers=HEADERS).json()["project"]
    imported_json = http.post("/api/visual/import", json_data={"project": as_json}, headers=HEADERS)
    assert imported_json.json()["project"]["id"] == "exported-3"

    upload = http.post(
        "/api/visual/assets",
        json_data={
            "filename": "logo.png",
            "contentBase64": base64.b64encode(PNG).decode(),
        },
        headers=HEADERS,
    )
    assert upload.status_code == 201
    assert upload.json()["asset"]["name"] == "logo.png"
    multipart = http.post(
        "/api/visual/assets", files={"file": ("icon.png", PNG, "image/png")}, headers=HEADERS
    )
    assert multipart.status_code == 201
    assets = http.get("/api/visual/assets", headers=HEADERS).json()["assets"]
    assert {a["name"] for a in assets} == {"logo.png", "icon.png"}
    served = http.get("/api/visual/assets/logo.png", headers=HEADERS)
    assert served.status_code == 200 and served.content == PNG
    assert http.get("/api/visual/assets/..%2Fsecret", headers=HEADERS).status_code in (400, 404)
    bad = http.post(
        "/api/visual/assets",
        json_data={
            "filename": "fake.png",
            "contentBase64": base64.b64encode(b"not a png").decode(),
        },
        headers=HEADERS,
    )
    assert bad.status_code == 400 and "error" in bad.json()


def test_shared_components_and_themes_api(client):
    http, _app, _tmp = client
    component = {
        "id": "banner",
        "name": "Banner",
        "propsSchema": {},
        "slots": ["default"],
        "root": {
            "id": "r",
            "type": "section",
            "children": [{"id": "s", "type": "slot", "children": []}],
        },
    }
    created = http.post(
        "/api/visual/components/shared", json_data={"component": component}, headers=HEADERS
    )
    assert created.status_code == 201
    shared = http.get("/api/visual/components/shared", headers=HEADERS).json()
    assert shared["components"][0]["id"] == "banner"
    assert http.delete("/api/visual/components/shared/banner", headers=HEADERS).json()["ok"]

    theme = {"name": "mine", "tokens": {"colors": {"primary": "#123456"}}, "dark": {"colors": {}}}
    assert (
        http.post("/api/visual/themes", json_data={"theme": theme}, headers=HEADERS).status_code
        == 201
    )
    themes = http.get("/api/visual/themes", headers=HEADERS).json()["themes"]
    assert "mine" in {t["name"] for t in themes}
    assert http.delete("/api/visual/themes/mine", headers=HEADERS).json()["ok"]
