import json

import pytest
from spanstack_cli import release


def _fixture_tree(tmp_path):
    root = tmp_path / "repo"
    (root / "packages" / "demo" / "src" / "demo").mkdir(parents=True)
    (root / "packages" / "demo" / "js" / "sdk").mkdir(parents=True)
    (root / "apps" / "studio" / "src-tauri").mkdir(parents=True)
    (root / "pyproject.toml").write_text('[project]\nname = "spanstack"\nversion = "0.11.0a0"\n')
    (root / "Cargo.toml").write_text(
        "[workspace]\nmembers = []\n\n[workspace.package]\n"
        'version = "0.11.0-alpha"\nlicense = "MIT"\n'
    )
    (root / "packages" / "demo" / "pyproject.toml").write_text(
        '[project]\nname = "demo"\nversion = "0.11.0a0"\n'
        'license = { text = "MIT" }\ndependencies = []\n'
    )
    (root / "packages" / "demo" / "src" / "demo" / "__init__.py").write_text(
        '__version__ = "0.11.0-alpha"\n'
    )
    (root / "packages" / "demo" / "js" / "sdk" / "package.json").write_text(
        json.dumps(
            {
                "name": "@spanstack/sdk",
                "version": "0.11.0-alpha",
                "license": "MIT",
                "dependencies": {"@spanstack/client": "0.11.0-alpha"},
            }
        )
    )
    (root / "apps" / "studio" / "src-tauri" / "Cargo.toml").write_text(
        '[package]\nname = "studio"\nversion = "0.11.0"\n'
    )
    (root / "apps" / "studio" / "src-tauri" / "tauri.conf.json").write_text(
        json.dumps({"version": "0.11.0"})
    )
    (root / "CHANGELOG.md").write_text("# Changelog\n\n## 0.11.0-alpha\n")
    (root / "LICENSE").write_text("MIT\n")
    return root


def test_bump_dry_run_then_apply(tmp_path):
    root = _fixture_tree(tmp_path)
    locations = release.find_version_locations(root)
    assert len(locations) >= 7
    dry = release.bump_version(root, "0.12.0-alpha", dry_run=True)
    assert dry["files_changed"] >= 6 and "0.12.0a0" in dry["diff"]
    assert "0.11.0a0" in (root / "pyproject.toml").read_text()  # untouched
    done = release.bump_version(root, "0.12.0-alpha", dry_run=False)
    assert done["new_version"] == "0.12.0-alpha"
    assert 'version = "0.12.0a0"' in (root / "pyproject.toml").read_text()
    assert (
        '__version__ = "0.12.0-alpha"' in (root / "packages/demo/src/demo/__init__.py").read_text()
    )
    pkg = json.loads((root / "packages/demo/js/sdk/package.json").read_text())
    assert pkg["version"] == "0.12.0-alpha"
    assert pkg["dependencies"]["@spanstack/client"] == "0.12.0-alpha"
    assert 'version = "0.12.0"' in (root / "apps/studio/src-tauri/Cargo.toml").read_text()
    with pytest.raises(ValueError):
        release.normalize_version("banana")


def test_conventional_commits_changelog_and_notes():
    commits = release.parse_conventional_commits(
        ["feat(cli): add deploy", "fix: a bug", "feat!: break it", "random subject"]
    )
    assert commits[2]["breaking"] and commits[3]["type"] == "other"
    section = release.generate_changelog(commits, "0.12.0-alpha")
    assert "## 0.12.0-alpha" in section and "Breaking changes" in section
    notes = release.release_notes("0.12.0-alpha", changelog_section=section)
    assert "NOT done" in notes  # section 0.8 honesty


def test_checksums_sbom_and_signing(tmp_path):
    root = _fixture_tree(tmp_path)
    dist = tmp_path / "dist"
    dist.mkdir()
    artifact = dist / "demo-0.11.0a0-py3-none-any.whl"
    artifact.write_bytes(b"fake wheel bytes")
    release.write_sha256sums(dist)
    assert release.verify_sha256sums(dist)["ok"]
    artifact.write_bytes(b"tampered")
    assert not release.verify_sha256sums(dist)["ok"]
    artifact.write_bytes(b"fake wheel bytes")

    sbom = release.generate_sbom(root)
    assert sbom["spdxVersion"] == "SPDX-2.3"
    names = {p["name"] for p in sbom["packages"]}
    assert "demo" in names and "@spanstack/sdk" in names

    key = b"k" * 32
    release.sign_file(artifact, key)
    assert release.verify_signature(artifact, key)
    assert not release.verify_signature(artifact, b"z" * 32)

    rsa = release.generate_rsa_keypair(512)  # test-size only, not secure
    release.sign_file(artifact, rsa, algorithm="rsa-sha256")
    assert release.verify_signature(artifact, {"n": rsa["n"], "e": rsa["e"]})
    artifact.write_bytes(b"tampered again")
    assert not release.verify_signature(artifact, {"n": rsa["n"], "e": rsa["e"]})


def test_validate_release_reports_gates(tmp_path):
    root = _fixture_tree(tmp_path)
    result = release.validate_release(root)
    by_name = {c["name"]: c for c in result["checks"]}
    assert by_name["version-consistency"]["ok"]
    assert not by_name["section-0.8-gates"]["ok"]  # expected pre-launch
    assert release.version_support_matrix()
