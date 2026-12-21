# Milestone 12 production CLI wiring smoke tests.
from __future__ import annotations

import json
from pathlib import Path

from spanstack_cli.main import main


def test_make_plugin_and_plugin_list(tmp_path: Path, capsys) -> None:
    assert main(["make:plugin", "demo-plugin", "--path", str(tmp_path / "plugins")]) == 0
    assert (tmp_path / "plugins" / "demo-plugin" / "plugin.json").exists()
    assert main(["plugin", "list", "--project", str(tmp_path)]) == 0
    assert "[]" in capsys.readouterr().out


def test_package_publish_search_install(tmp_path: Path, capsys) -> None:
    registry = tmp_path / "registry"
    project = tmp_path / "project"
    project.mkdir()
    source = Path(__file__).parents[3] / "examples" / "plugins" / "hello-world"
    assert main(["package", "publish", "--registry", str(registry), "--source", str(source)]) == 0
    capsys.readouterr()
    assert main(["package", "search", "--registry", str(registry), "--query", "hello"]) == 0
    assert "hello" in capsys.readouterr().out.lower()
    assert (
        main(
            [
                "package",
                "install",
                "hello-world",
                "--registry",
                str(registry),
                "--project",
                str(project),
                "--enable",
            ]
        )
        == 0
    )
    assert (project / "spanstack-lock.json").exists()
    assert main(["package", "list", "--project", str(project)]) == 0
    assert "hello-world" in capsys.readouterr().out


def test_deploy_generate_check_plan(tmp_path: Path, capsys) -> None:
    out = tmp_path / "deploy"
    assert main(["deploy", "generate", "--out", str(out), "--app", "demo"]) == 0
    assert (out / "Dockerfile").exists()
    capsys.readouterr()
    assert main(["deploy", "check", str(out)]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True
    assert main(["deploy", "plan", str(out)]) == 0
    capsys.readouterr()
    assert main(["deploy", "rollout", "--strategy", "canary"]) == 0


def test_docs_build_and_upgrade(tmp_path: Path, capsys) -> None:
    root = Path(__file__).parents[3]
    out = tmp_path / "site"
    assert (
        main(
            [
                "docs",
                "build",
                "--docs",
                str(root / "docs"),
                "--out",
                str(out),
                "--packages",
                str(root / "packages"),
            ]
        )
        == 0
    )
    assert (out / "index.html").exists() or list(out.glob("*.html"))
    capsys.readouterr()
    assert (
        main(
            [
                "upgrade",
                "check",
                "0.11.0-alpha",
                "0.12.0-alpha",
                "--changelog",
                str(root / "CHANGELOG.md"),
            ]
        )
        == 0
    )


def test_release_bump_dry_run_and_support(capsys) -> None:
    root = Path(__file__).parents[3]
    assert main(["release", "bump", "0.12.0-alpha", "--root", str(root)]) == 0
    assert "dry-run" in capsys.readouterr().out
    assert main(["release", "support"]) == 0


def test_backup_round_trip_cli(tmp_path: Path) -> None:
    source = tmp_path / "data.txt"
    source.write_text("spanstack", encoding="utf-8")
    archive = tmp_path / "backup.tar.gz"
    assert main(["backup", "create", str(source), "--out", str(archive)]) == 0
    dest = tmp_path / "restored"
    assert main(["backup", "restore", "--archive", str(archive), "--dest", str(dest)]) == 0
    assert list(dest.rglob("data.txt"))
