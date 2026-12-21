import json

from spanstack_cli import audit


def _fixture(tmp_path):
    root = tmp_path / "repo"
    (root / "pkg").mkdir(parents=True)
    # Assembled at runtime so this test file holds no literal secret.
    fake_key = "AKIA" + "A" * 16
    (root / "pkg" / "bad.py").write_text(
        f'KEY = "{fake_key}"\n'
        'api_key = "' + "supersecret" + 'value123"\n'
        "value = eval(user_input)\n"
        "import subprocess\nsubprocess.run(cmd, shell=True)\n"
    )
    (root / "pkg" / "ok.py").write_text(
        'api_key = "changeme"\n# eval( in a comment is skipped\nx = 1\n'
    )
    (root / "pyproject.toml").write_text(
        '[project]\nname = "demo"\nversion = "0.1.0"\n'
        'license = { text = "MIT" }\ndependencies = ["requests>=2"]\n'
    )
    (root / "package.json").write_text(
        json.dumps(
            {
                "name": "demo-js",
                "version": "0.1.0",
                "license": "MIT",
                "dependencies": {"left-pad": "1.0.0"},
            }
        )
    )
    return root


def test_secrets_scan_redacts_and_allowlist(tmp_path):
    root = _fixture(tmp_path)
    findings = audit.scan_secrets(root)
    kinds = {f["kind"] for f in findings}
    assert "aws-access-key" in kinds and "generic-assignment" in kinds
    assert all("supersecret" + "value123" not in f["excerpt"] for f in findings)
    assert not any(f["file"].endswith("ok.py") for f in findings)
    allowed = audit.scan_secrets(root, allowlist=["pkg/bad.py"])
    assert allowed == []
    reviewed = audit.scan_secrets(root, allowlist=["pkg/bad.py"], include_reviewed=True)
    assert reviewed and all(f["reviewed"] for f in reviewed)


def test_unsafe_patterns(tmp_path):
    root = _fixture(tmp_path)
    findings = audit.scan_unsafe_patterns(root)
    kinds = {f["kind"] for f in findings}
    assert {"eval", "shell-true"} <= kinds
    assert not any(f["file"].endswith("ok.py") for f in findings)


def test_dependency_inventory_and_audit_repo(tmp_path):
    root = _fixture(tmp_path)
    deps = audit.dependency_inventory(root)
    by_name = {d["name"]: d for d in deps}
    assert by_name["demo"]["license"] == "MIT"
    assert by_name["demo-js"]["ecosystem"] == "npm"
    assert by_name["requests"]["license"] == "NOASSERTION"
    report = audit.audit_repo(root)
    assert report["summary"]["dependencies"] == len(deps)
    assert report["summary"]["secret_unreviewed"] >= 2
