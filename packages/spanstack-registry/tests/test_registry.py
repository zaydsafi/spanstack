# Registry store/server/client/marketplace (Milestone 12).
import json
import threading
import urllib.request
from pathlib import Path

import pytest
from spanstack_registry import (
    ConflictError,
    Marketplace,
    RegistryClient,
    RegistryError,
    RegistryStore,
    checksum,
    package_list,
    package_remove,
    render_readme,
    resolve_dependencies,
    serve_registry,
    sign,
    verify,
)

REPO = Path(__file__).resolve().parents[3]
HELLO = REPO / "examples" / "plugins" / "hello-world"
AUDIT = REPO / "examples" / "plugins" / "audit-logger"


def write_plugin(root: Path, name, version="1.0.0", dependencies=None, **extra):
    directory = root / f"{name}-{version}"
    directory.mkdir(parents=True, exist_ok=True)
    manifest = {
        "name": name,
        "version": version,
        "author": "Test",
        "description": f"{name} plugin",
        "permissions": [],
        "hooks": ["app.startup"],
        "dependencies": dependencies or {},
        "entrypoint": "plugin:register",
        **extra,
    }
    (directory / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    (directory / "plugin.py").write_text(
        f"def register(ctx):\n    ctx.on('app.startup', lambda app=None: '{name}')\n",
        encoding="utf-8",
    )
    (directory / "README.md").write_text(f"# {name}\n\nDocs for **{name}**.\n")
    return directory


# -- signing --------------------------------------------------------------------


def test_sign_verify_and_tamper():
    data = b"artifact-bytes"
    signature = sign("hello", "1.0.0", data, "key")
    assert verify("hello", "1.0.0", data, signature, "key")
    assert not verify("hello", "1.0.0", b"tampered", signature, "key")
    assert not verify("hello", "1.0.0", data, signature, "wrong-key")
    assert not verify("hello", "1.0.0", data, None, "key")
    assert checksum(data) != checksum(b"tampered")


# -- store ------------------------------------------------------------------------


def test_publish_search_download_immutability_yank(tmp_path):
    store = RegistryStore(tmp_path / "registry")
    client = RegistryClient(tmp_path / "registry")
    record = client.publish(HELLO)
    assert record["name"] == "hello-world" and record["checksum"]
    with pytest.raises(RegistryError, match="immutable"):
        client.publish(HELLO)
    assert [p["name"] for p in store.search("hello")] == ["hello-world"]
    assert store.search("nope") == []
    assert store.search(category="utilities")[0]["name"] == "hello-world"
    data, downloaded = store.download("hello-world", "1.0.0")
    assert data and downloaded["downloads"] == 1
    assert store.stats()["downloads"] == 1

    store.yank("hello-world", "1.0.0", reason="broken")
    assert store.search("hello") == []
    assert store.latest("hello-world") is None
    with pytest.raises(RegistryError, match="yanked"):
        store.download("hello-world", "1.0.0")
    data, _ = store.download("hello-world", "1.0.0", allow_yanked=True)
    assert data


def test_publish_checksum_and_signature_mismatch_rejected(tmp_path):
    store = RegistryStore(tmp_path / "registry")
    metadata = {"name": "x", "version": "1.0.0", "checksum": "0" * 64}
    with pytest.raises(RegistryError, match="checksum mismatch"):
        store.publish(metadata, b"bytes")
    metadata = {
        "name": "x",
        "version": "1.0.0",
        "signature": sign("x", "1.0.0", b"bytes", "other-key"),
    }
    with pytest.raises(RegistryError, match="signature"):
        store.publish(metadata, b"bytes", signing_key="real-key")
    record = store.publish({"name": "x", "version": "1.0.0"}, b"bytes", signing_key="real-key")
    assert verify("x", "1.0.0", b"bytes", record["signature"], "real-key")


def test_api_keys_hashed_and_verified(tmp_path):
    store = RegistryStore(tmp_path / "registry")
    key = store.create_api_key("ci")
    assert store.verify_api_key(key)
    assert not store.verify_api_key("nxr_wrong")
    assert not store.verify_api_key(None)
    index_text = (tmp_path / "registry" / "index.json").read_text()
    assert key not in index_text  # only the hash is stored


def test_readme_sanitized():
    html = render_readme("# Title\n\n<script>alert(1)</script>\n\n- **bold** `code`")
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert "<h2>Title</h2>" in html
    assert "<strong>bold</strong>" in html and "<code>code</code>" in html


# -- client end-to-end (local transport) ---------------------------------------------


def test_install_search_list_update_remove(tmp_path):
    registry = tmp_path / "registry"
    client = RegistryClient(registry, signing_key="secret")
    client.publish(write_plugin(tmp_path / "src", "alpha", "1.0.0"))
    client.publish(write_plugin(tmp_path / "src", "alpha", "1.1.0"))
    project = tmp_path / "project"
    result = client.install("alpha", project, version_range="^1.0.0")
    assert result["installed"] == {"alpha": "1.1.0"}
    assert (project / "plugins" / "alpha" / "plugin.py").is_file()
    lock = json.loads((project / "spanstack-lock.json").read_text())
    assert lock["packages"]["alpha"]["version"] == "1.1.0"
    assert lock["packages"]["alpha"]["signature"].startswith("hmac-sha256:")
    assert [e["name"] for e in package_list(project)] == ["alpha"]
    assert client.updates(project) == []

    client.publish(write_plugin(tmp_path / "src", "alpha", "1.2.0"))
    assert client.updates(project) == [{"name": "alpha", "installed": "1.1.0", "latest": "1.2.0"}]
    assert client.update(project, "alpha")["updated"] == {"alpha": "1.2.0"}
    assert package_remove("alpha", project)["removed"] is True
    assert package_list(project) == []
    assert not (project / "plugins" / "alpha").exists()


def test_install_dependencies_and_conflict(tmp_path):
    client = RegistryClient(tmp_path / "registry")
    client.publish(write_plugin(tmp_path / "src", "lib", "1.0.0"))
    client.publish(write_plugin(tmp_path / "src", "lib", "2.0.0"))
    client.publish(write_plugin(tmp_path / "src", "app", "1.0.0", dependencies={"lib": "^1.0.0"}))
    project = tmp_path / "project"
    result = client.install("app", project)
    assert result["installed"] == {"app": "1.0.0", "lib": "1.0.0"}
    with pytest.raises(RegistryError, match="required by app"):
        client.remove("lib", project)

    client.publish(write_plugin(tmp_path / "src", "needy", "1.0.0", dependencies={"lib": "^2.0.0"}))
    client.publish(
        write_plugin(
            tmp_path / "src",
            "both",
            "1.0.0",
            dependencies={"app": "*", "needy": "*"},
        )
    )
    with pytest.raises(ConflictError) as caught:
        client.install("both", tmp_path / "project2")
    assert any("lib" in conflict for conflict in caught.value.conflicts)
    # Failed install left nothing behind.
    assert package_list(tmp_path / "project2") == []


def test_resolve_dependencies_pure():
    available = {
        "a": [{"version": "1.0.0", "dependencies": {"b": ">=1.0.0,<2.0.0"}}],
        "b": [{"version": "1.5.0"}, {"version": "2.0.0"}],
    }
    assert resolve_dependencies(available, {"a": "*"}) == {"a": "1.0.0", "b": "1.5.0"}
    with pytest.raises(ConflictError, match="not found"):
        resolve_dependencies({}, {"ghost": "*"})


def test_install_tampered_artifact_rejected(tmp_path):
    registry = tmp_path / "registry"
    client = RegistryClient(registry, signing_key="secret")
    client.publish(HELLO)
    artifact = registry / "artifacts" / "hello-world" / "1.0.0.zip"
    artifact.write_bytes(b"tampered-bytes")
    with pytest.raises(RegistryError, match="checksum mismatch"):
        client.install("hello-world", tmp_path / "project")
    assert package_list(tmp_path / "project") == []
    assert not (tmp_path / "project" / "plugins" / "hello-world").exists()


def test_install_wrong_signing_key_rejected(tmp_path):
    registry = tmp_path / "registry"
    RegistryClient(registry, signing_key="publisher-key").publish(HELLO)
    attacker = RegistryClient(registry, signing_key="wrong-key")
    with pytest.raises(RegistryError, match="signature verification failed"):
        attacker.install("hello-world", tmp_path / "project")


# -- marketplace ------------------------------------------------------------------------


def test_marketplace_ratings_trending_featured_updates(tmp_path):
    registry = tmp_path / "registry"
    client = RegistryClient(registry)
    client.publish(HELLO)
    client.publish(AUDIT)
    market = Marketplace(registry, project_dir=tmp_path / "project")
    market.rate("hello-world", "salahuddin", 5, "great")
    market.rate("hello-world", "other", 3)
    market.rate("hello-world", "salahuddin", 4, "updated")  # replaces own review
    detail = market.detail("hello-world")
    assert detail["rating"] == 3.5 and detail["reviews"] == 2
    assert "Hello" in detail["readme_html"] or "hello-world" in detail["readme_html"]
    with pytest.raises(RegistryError, match="between 1 and 5"):
        market.rate("hello-world", "x", 9)

    client.download("audit-logger", "1.0.0")
    client.download("audit-logger", "1.0.0")
    assert market.trending()[0]["name"] == "audit-logger"
    assert market.trending()[0]["recent_downloads"] == 2
    categories = {c["name"]: c["packages"] for c in market.categories()}
    assert categories["utilities"] == 1 and categories["security"] == 1

    browse = market.browse(query="audit")
    assert [p["name"] for p in browse["packages"]] == ["audit-logger"]
    market.install("hello-world")
    assert market.browse()["packages"][0]["installed_version"] in (None, "1.0.0")
    assert market.updates() == []
    client.publish(write_plugin(tmp_path / "src", "hello-world", "1.1.0"))
    assert market.updates() == [{"name": "hello-world", "installed": "1.0.0", "latest": "1.1.0"}]


# -- real HTTP server ---------------------------------------------------------------------


@pytest.fixture()
def http_registry(tmp_path):
    store = RegistryStore(tmp_path / "registry")
    api_key = store.create_api_key("test")
    server = serve_registry(store, host="127.0.0.1", port=0, signing_key="secret")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    yield f"http://127.0.0.1:{port}", api_key, tmp_path
    server.shutdown()
    server.server_close()


def test_http_publish_search_install_and_auth(http_registry):
    base_url, api_key, tmp_path = http_registry
    anonymous = RegistryClient(base_url)
    with pytest.raises(RegistryError, match="unauthorized"):
        anonymous.publish(HELLO)

    client = RegistryClient(base_url, api_key=api_key, signing_key="secret")
    record = client.publish(HELLO)
    assert record["signature"].startswith("hmac-sha256:")
    assert [p["name"] for p in anonymous.search("hello")] == ["hello-world"]
    assert anonymous.detail("hello-world")["latest"]["version"] == "1.0.0"
    assert anonymous.stats()["packages"] == 1

    project = tmp_path / "project"
    result = client.install("hello-world", project)
    assert result["installed"] == {"hello-world": "1.0.0"}
    assert (project / "plugins" / "hello-world" / "plugin.json").is_file()

    with urllib.request.urlopen(f"{base_url}/registry/categories", timeout=5) as resp:
        categories = json.loads(resp.read())["categories"]
    assert any(c["name"] == "utilities" and c["packages"] == 1 for c in categories)

    client.yank("hello-world", "1.0.0", reason="test")
    assert anonymous.search("hello") == []
