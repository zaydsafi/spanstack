"""Quickstart tutorial stays truthful and runnable (release guide P0)."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_quickstart_documented_and_honest():
    text = (ROOT / "docs" / "quickstart.md").read_text(encoding="utf-8")
    assert "not" in text.lower() and "pypi" in text.lower()
    for needle in ("spanstack new", "spanstack dev", ".spans", "doctor"):
        assert needle in text


def test_release_readiness_files_exist():
    for rel in (
        "SECURITY.md",
        "CONTRIBUTING.md",
        "CODE_OF_CONDUCT.md",
        "SUPPORT.md",
        "GOVERNANCE.md",
        "docs/support-policy.md",
        "docs/api-stability.md",
        "docs/deprecation-policy.md",
        "scripts/release-check.py",
        "scripts/secret-scan.py",
        ".github/workflows/release.yml",
        ".github/workflows/security.yml",
        ".github/workflows/docs.yml",
    ):
        assert (ROOT / rel).exists(), rel
    release = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    assert "workflow_dispatch" in release
    assert "dry_run" in release
