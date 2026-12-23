# scripts/secret-scan.py: patterns, allowlist, exit codes, redaction,
# tracked-files mode. Fixture secrets are assembled at runtime so this
# file does not itself contain literal secrets.
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "secret-scan.py"

_spec = importlib.util.spec_from_file_location("secret_scan", SCRIPT)
assert _spec is not None and _spec.loader is not None
secret_scan = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(secret_scan)


def _write(root: Path, name: str, content: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def test_clean_tree_exits_zero(tmp_path, capsys):
    _write(tmp_path, "app.py", "x = 1\n")
    assert secret_scan.main(["--root", str(tmp_path)]) == 0
    assert "0 unreviewed" in capsys.readouterr().out


def test_finds_keys_and_redacts_values(tmp_path, capsys):
    aws = "AKIA" + "1234567890ABCDEF"
    generic = "hunter2-" + "x9f8e7d6c5b4a3"
    _write(tmp_path, "config.py", f'key = "{aws}"\npassword = "{generic}"\n')
    assert secret_scan.main(["--root", str(tmp_path), "--json"]) == 1
    out = capsys.readouterr().out
    assert aws not in out and generic not in out  # redacted
    findings = json.loads(out)["findings"]
    assert {f["kind"] for f in findings} == {"aws-access-key", "generic-assignment"}
    assert all(f["file"] == "config.py" for f in findings)


def test_private_key_needs_body_not_just_header(tmp_path):
    header = "-----BEGIN " + "PRIVATE KEY-----"
    _write(tmp_path, "check.py", f'assert pem.startswith("{header}")\n')
    assert secret_scan.main(["--root", str(tmp_path)]) == 0
    body = "A" * 64
    _write(tmp_path, "key.pem", f"{header}\n{body}\n-----END PRIVATE KEY-----\n")
    assert secret_scan.main(["--root", str(tmp_path)]) == 1


def test_placeholders_and_fixtures_not_flagged(tmp_path):
    _write(
        tmp_path,
        "tests/test_app.py",
        'secret = "test-secret-value-123"\n'
        'password = "fake-password-123"\n'
        'api_key = "sk_' + 'test_1234567890"\n',
    )
    assert secret_scan.main(["--root", str(tmp_path)]) == 0


def test_allowlist_reviewed_findings(tmp_path, capsys):
    token = "ghp_" + "a" * 40
    _write(tmp_path, "fixture.txt", f"token {token}\n")
    assert secret_scan.main(["--root", str(tmp_path)]) == 1
    capsys.readouterr()
    _write(
        tmp_path,
        ".spanstack-audit-allowlist",
        "# reviewed fixture, not a real token\nfixture.txt:1\n",
    )
    assert secret_scan.main(["--root", str(tmp_path)]) == 0
    assert secret_scan.main(["--root", str(tmp_path), "--include-reviewed"]) == 0
    assert "reviewed fixture.txt:1" in capsys.readouterr().out


def test_usage_errors_exit_two(tmp_path):
    assert secret_scan.main(["--root", str(tmp_path / "missing")]) == 2
    assert secret_scan.main(["--root", str(tmp_path), str(tmp_path / "missing.py")]) == 2
    assert secret_scan.main(["--root", str(tmp_path), "--allowlist", "nope.txt"]) == 2


def test_explicit_paths_override(tmp_path):
    token = "xoxb-" + "1234567890-abcdefghij"
    _write(tmp_path, "a.txt", f"{token}\n")
    _write(tmp_path, "b.txt", "clean\n")
    assert secret_scan.main(["--root", str(tmp_path), str(tmp_path / "b.txt")]) == 0
    assert secret_scan.main(["--root", str(tmp_path), str(tmp_path / "a.txt")]) == 1


def test_tracked_files_mode_skips_untracked(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    _write(tmp_path, "tracked.py", "x = 1\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "tracked.py"], check=True)
    # Untracked secret must not flag in tracked mode (it is not committed)...
    _write(tmp_path, "untracked.py", 'password = "hunter2-' + 'x9f8e7d6c5b4a3"\n')
    assert secret_scan.main(["--root", str(tmp_path)]) == 0
    # ...but staging it makes it tracked and it flags.
    subprocess.run(["git", "-C", str(tmp_path), "add", "untracked.py"], check=True)
    assert secret_scan.main(["--root", str(tmp_path)]) == 1


def test_script_runs_standalone():
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--help"], capture_output=True, text=True, timeout=30
    )
    assert proc.returncode == 0
    assert "Exit codes: 0 clean, 1 unreviewed findings, 2" in proc.stdout
