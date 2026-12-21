# `spanstack visual ...` CLI commands (Milestone 8).
import threading
import urllib.request

from spanstack_cli.main import main
from spanstack_cli.visual import serve_directory


def test_visual_new_list_generate_export_import(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["visual", "new", "My Site", "--template", "landing"]) == 0
    out = capsys.readouterr().out
    assert "my-site" in out
    assert (tmp_path / ".spanstack/visual/projects/my-site.json").is_file()

    assert main(["visual", "list"]) == 0
    assert "My Site" in capsys.readouterr().out

    assert main(["visual", "generate", "my-site", "--target", "html", "--out", "site"]) == 0
    assert "wrote index.html" in capsys.readouterr().out
    assert (tmp_path / "site/index.html").is_file()
    assert "Build Anything. Connect Everything." in (tmp_path / "site/index.html").read_text()

    # Manual edit -> conflict exit code, --force overwrites.
    (tmp_path / "site/index.html").write_text("manual")
    assert main(["visual", "generate", "my-site", "--out", "site"]) == 1
    assert "CONFLICT" in capsys.readouterr().out
    assert main(["visual", "generate", "my-site", "--out", "site", "--force"]) == 0
    capsys.readouterr()

    assert (
        main(
            [
                "visual",
                "generate",
                "my-site",
                "--target",
                "react",
                "--styling",
                "tailwind",
                "--out",
                "site-react",
            ]
        )
        == 0
    )
    assert (tmp_path / "site-react/src/App.tsx").is_file()
    capsys.readouterr()

    assert main(["visual", "export", "my-site", "--out", "backup.zip"]) == 0
    assert (tmp_path / "backup.zip").is_file()
    capsys.readouterr()
    assert main(["visual", "import", "backup.zip"]) == 0
    assert "my-site-2" in capsys.readouterr().out

    assert main(["visual", "generate", "nope"]) == 1
    assert "error" in capsys.readouterr().err


def test_visual_serve_directory_serves_generated_site(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["visual", "new", "Served", "--template", "landing"]) == 0
    assert main(["visual", "generate", "served", "--out", "site"]) == 0
    capsys.readouterr()
    server = serve_directory(tmp_path / "site", "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        body = urllib.request.urlopen(f"http://127.0.0.1:{port}/").read().decode()
        assert "Build Anything. Connect Everything." in body
    finally:
        server.shutdown()
        server.server_close()
