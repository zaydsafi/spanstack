# Workspace confinement, tree, CRUD, settings, search/replace.
import json

import pytest
from spanstack_studio import StudioError, Workspace
from spanstack_studio.workspace import load_recent_workspaces, record_recent_workspace


@pytest.fixture()
def workspace(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.spans").write_text("print(1)\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("# hi\n", encoding="utf-8")
    return Workspace(tmp_path)


def test_confinement_blocks_escapes(workspace, tmp_path):
    outside = tmp_path.parent / "outside.txt"
    for bad in ("../outside.txt", "../../etc/passwd", str(outside), "/etc/passwd"):
        with pytest.raises(StudioError) as excinfo:
            workspace.resolve(bad)
        assert excinfo.value.status == 400
    # Internal normalisation and absolute-inside are fine.
    assert workspace.resolve("src/../README.md") == tmp_path / "README.md"
    assert workspace.resolve(str(tmp_path / "README.md")) == tmp_path / "README.md"


def test_confinement_blocks_symlink_escape(workspace, tmp_path):
    secret = tmp_path.parent / "secret.txt"
    secret.write_text("secret", encoding="utf-8")
    (tmp_path / "link.txt").symlink_to(secret)
    with pytest.raises(StudioError):
        workspace.read("link.txt")
    tree_paths = [entry["path"] for entry in workspace.tree()["entries"]]
    assert "link.txt" not in tree_paths


def test_tree_ignores_vcs_and_build_dirs(workspace, tmp_path):
    for ignored in (".git", "node_modules", ".venv", "target", "__pycache__", "dist", ".spanstack"):
        directory = tmp_path / ignored
        directory.mkdir()
        (directory / "junk.txt").write_text("junk", encoding="utf-8")
    tree = workspace.tree()
    names = [entry["name"] for entry in tree["entries"]]
    assert names == ["src", "README.md"]
    src = tree["entries"][0]
    assert src["type"] == "dir"
    assert src["children"][0]["path"] == "src/main.spans"


def test_crud_roundtrip(workspace, tmp_path):
    assert workspace.create("notes/todo.txt", content="one")["ok"]
    assert workspace.read("notes/todo.txt")["content"] == "one"
    workspace.write("notes/todo.txt", "two")
    assert (tmp_path / "notes" / "todo.txt").read_text() == "two"
    workspace.create("empty-dir", directory=True)
    assert (tmp_path / "empty-dir").is_dir()
    workspace.rename("notes/todo.txt", "notes/done.txt")
    assert workspace.read("notes/done.txt")["content"] == "two"
    workspace.delete("notes")
    assert not (tmp_path / "notes").exists()
    with pytest.raises(StudioError):
        workspace.create("README.md")
    with pytest.raises(StudioError):
        workspace.delete("")


def test_read_binary_detection(workspace, tmp_path):
    (tmp_path / "blob.bin").write_bytes(b"\x00\x01\x02binary")
    result = workspace.read("blob.bin")
    assert result["binary"] is True
    assert result["content"] is None
    assert result["size"] == 9


def test_settings_roundtrip_and_merge(workspace, tmp_path):
    assert workspace.get_settings() == {}
    workspace.put_settings({"theme": "dark", "fontSize": 14})
    workspace.put_settings({"fontSize": 16})
    assert workspace.get_settings() == {"theme": "dark", "fontSize": 16}
    stored = json.loads((tmp_path / ".spanstack" / "studio.json").read_text())
    assert stored["theme"] == "dark"


def test_recent_workspaces_in_config_dir(tmp_path):
    config_dir = tmp_path / "config"
    record_recent_workspace(tmp_path / "a", config_dir)
    record_recent_workspace(tmp_path / "b", config_dir)
    record_recent_workspace(tmp_path / "a", config_dir)
    recent = load_recent_workspaces(config_dir)
    assert recent[0].endswith("/a")
    assert len(recent) == 2
    assert (config_dir / "spanstack" / "studio.json").is_file()


def test_search_and_replace_with_undo(workspace, tmp_path):
    (tmp_path / "a.txt").write_text("Hello world\nhello there\n", encoding="utf-8")
    (tmp_path / "b.txt").write_text("say hello\n", encoding="utf-8")
    result = workspace.search("hello")
    assert len(result["matches"]) == 3
    assert result["truncated"] is False
    assert workspace.search("hello", case_sensitive=True)["matches"][0]["path"] == "a.txt"
    assert len(workspace.search("hell.", regex=True)["matches"]) == 3
    assert len(workspace.search("hell", whole_word=True)["matches"]) == 0

    preview = workspace.replace("hello", "bye", dry_run=True)
    assert preview["files_changed"] == 2
    assert preview["replacements"] == 3
    assert len(preview["preview"]) == 3
    assert "hello" in (tmp_path / "b.txt").read_text()

    applied = workspace.replace("hello", "bye")
    assert applied["replacements"] == 3
    assert (tmp_path / "b.txt").read_text() == "say bye\n"
    assert workspace.undo_replace() == {"ok": True, "files_restored": 2}
    assert (tmp_path / "b.txt").read_text() == "say hello\n"
    assert workspace.undo_replace() == {"ok": False}
    with pytest.raises(StudioError):
        workspace.search("[unclosed", regex=True)
