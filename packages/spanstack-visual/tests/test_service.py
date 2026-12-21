# VisualService: CRUD, confinement, history, assets, zip safety, themes.
import io
import json
import zipfile

import pytest
from spanstack_visual import VisualError, VisualService, make_node

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="1" height="1"/></svg>'


@pytest.fixture()
def service(tmp_path):
    return VisualService(tmp_path)


def test_project_crud_and_pages(service, tmp_path):
    document = service.create_project("My Site", template="landing")
    assert document["id"] == "my-site"
    assert (tmp_path / ".spanstack/visual/projects/my-site.json").is_file()
    with pytest.raises(VisualError, match="already exists"):
        service.create_project("My Site")
    assert [p["id"] for p in service.list_projects()] == ["my-site"]

    document = service.add_page("my-site", "About Us")
    assert document["pages"][-1]["route"] == "/about-us"
    document = service.update_page("my-site", "about-us", {"name": "About", "route": "/about"})
    assert document["pages"][-1]["name"] == "About"
    document = service.delete_page("my-site", "about-us")
    assert len(document["pages"]) == 1
    with pytest.raises(VisualError, match="at least one page"):
        service.delete_page("my-site", "home")

    root_id = document["pages"][0]["root"]["id"]
    document = service.patch(
        "my-site",
        "home",
        {"kind": "add", "parentId": root_id, "node": make_node("badge", {"text": "Patched"})},
    )
    assert "Patched" in json.dumps(document)

    assert service.delete_project("my-site")["ok"]
    with pytest.raises(VisualError, match="unknown project"):
        service.get_project("my-site")


def test_history_snapshots_restore_and_cap(service):
    service.create_project("Hist")
    first = service.list_history("hist")
    assert first and first[0]["name"] == "created"
    document = service.get_project("hist")
    document["name"] = "Hist Renamed"
    service.save_project("hist", document)
    named = service.create_snapshot("hist", name="checkpoint")
    history = service.list_history("hist")
    assert history[0]["version"] == named["version"]
    assert history[0]["name"] == "checkpoint"
    restored = service.restore_history("hist", first[0]["version"])
    assert restored["name"] == "Hist"
    with pytest.raises(VisualError, match="invalid history version"):
        service.restore_history("hist", "../../etc/passwd")
    for index in range(60):
        doc = service.get_project("hist")
        doc["name"] = f"Hist {index}"
        service.save_project("hist", doc)
    assert len(service.list_history("hist")) <= 50


def test_confinement_and_id_sanitization(service):
    with pytest.raises(VisualError, match="unknown project"):
        service.get_project("../../etc/passwd")
    document = service.create_project("Safe")
    with pytest.raises(VisualError, match="escapes the workspace"):
        service.generate_project("safe", output_dir="../outside")
    with pytest.raises(VisualError, match="does not match"):
        service.save_project("safe", {**document, "id": "other"})


def test_assets_validation_and_serving(service):
    asset = service.upload_asset("Logo.PNG", PNG)
    assert asset["name"] == "logo.png"
    assert service.asset_path("logo.png").is_file()
    assert service.asset_media_type("logo.png") == "image/png"
    assert service.upload_asset("icon.svg", SVG)["name"] == "icon.svg"
    assert {a["name"] for a in service.list_assets()} == {"logo.png", "icon.svg"}
    with pytest.raises(VisualError, match="does not match"):
        service.upload_asset("fake.png", b"not a png at all........")
    with pytest.raises(VisualError, match="unsupported asset type"):
        service.upload_asset("evil.exe", b"MZ....")
    with pytest.raises(VisualError, match="must not contain <script>"):
        service.upload_asset("x.svg", b"<svg><script>alert(1)</script></svg>")
    with pytest.raises(VisualError, match="too large"):
        service.upload_asset("big.png", PNG + b"\x00" * (6 * 1024 * 1024))
    with pytest.raises(VisualError, match="unknown asset"):
        service.asset_path("../projects/safe.json")


def test_export_import_zip_and_zip_slip(service, tmp_path):
    service.create_project("Exported", template="landing")
    service.upload_asset("logo.png", PNG)
    archive = service.export_zip("exported")
    other = VisualService(tmp_path / "elsewhere")
    imported = other.import_zip(archive)
    assert imported["id"] == "exported"
    assert {a["name"] for a in other.list_assets()} == {"logo.png"}
    # Re-import gets a fresh id instead of overwriting.
    assert other.import_zip(archive)["id"] == "exported-2"

    evil = io.BytesIO()
    with zipfile.ZipFile(evil, "w") as zf:
        zf.writestr("../evil.txt", "pwned")
        zf.writestr("project.json", "{}")
    with pytest.raises(VisualError, match="unsafe path"):
        service.import_zip(evil.getvalue())
    assert not (tmp_path / "evil.txt").exists()
    with pytest.raises(VisualError, match="no project.json"):
        empty = io.BytesIO()
        with zipfile.ZipFile(empty, "w") as zf:
            zf.writestr("readme.txt", "hi")
        service.import_zip(empty.getvalue())


def test_shared_components_and_themes(service):
    definition = {
        "id": "banner",
        "name": "Banner",
        "propsSchema": {},
        "slots": ["default"],
        "root": make_node("section", children=[make_node("slot")]),
    }
    service.upsert_shared_component(definition)
    assert service.library()["customComponents"][0]["id"] == "banner"
    assert service.delete_shared_component("banner")["ok"]
    with pytest.raises(VisualError, match="unknown shared component"):
        service.delete_shared_component("banner")

    service.create_project("Themed")
    document = service.apply_theme("themed", "ocean")
    assert document["theme"]["name"] == "ocean"
    custom = {"name": "mine", "tokens": {"colors": {"primary": "#123456"}}, "dark": {"colors": {}}}
    service.upsert_shared_theme(custom)
    assert service.apply_theme("themed", "mine")["theme"]["tokens"]["colors"] == {
        "primary": "#123456"
    }
    assert service.delete_shared_theme("mine")["ok"]
    with pytest.raises(VisualError, match="unknown theme"):
        service.apply_theme("themed", "nope")


def test_generate_project_writes_and_reports(service, tmp_path):
    service.create_project("Gen", template="landing")
    service.upload_asset("logo.png", PNG)
    report = service.generate_project("gen", target="html", output_dir="site")
    assert report["outputDir"] == "site"
    assert (tmp_path / "site/index.html").is_file()
    assert (tmp_path / "site/assets/logo.png").is_file()
    assert not report["conflicts"]
    (tmp_path / "site/index.html").write_text("manual")
    conflict = service.generate_project("gen", target="html", output_dir="site")
    assert conflict["conflicts"] == ["index.html"]
    default = service.generate_project("gen", target="react")
    assert default["outputDir"] == ".spanstack/visual/generated/gen/react"
    assert (tmp_path / default["outputDir"] / "src/App.tsx").is_file()
