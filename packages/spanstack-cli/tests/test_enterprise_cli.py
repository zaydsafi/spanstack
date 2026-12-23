from spanstack_cli.main import main
from spanstack_enterprise import AuditLog


def test_tenant_cli_lifecycle(tmp_path, capsys):
    db = str(tmp_path / "tenants.sqlite3")
    assert main(["tenant", "create", "acme", "--name", "Acme Inc", "--db", db]) == 0
    assert main(["tenant", "list", "--db", db]) == 0
    assert "acme" in capsys.readouterr().out
    assert main(["tenant", "export", "acme", "--db", db]) == 0
    assert main(["tenant", "suspend", "acme", "--db", db]) == 0
    assert main(["tenant", "delete", "acme", "--db", db]) == 2  # usage: needs --yes
    assert main(["tenant", "delete", "acme", "--db", db, "--yes"]) == 0


def test_audit_cli_verify_and_export(tmp_path, capsys):
    db = str(tmp_path / "audit.sqlite3")
    log = AuditLog(db)
    log.record("ada", "login", "session")
    log.close()
    assert main(["audit", "verify", "--db", db]) == 0
    assert "OK" in capsys.readouterr().out
    out = tmp_path / "audit.json"
    assert main(["audit", "export", "--db", db, "--out", str(out)]) == 0
    assert "login" in out.read_text()


def test_keys_cli(tmp_path, capsys):
    db = str(tmp_path / "keys.sqlite3")
    assert main(["keys", "create", "ci", "--scope", "notes.read", "--db", db]) == 0
    out = capsys.readouterr().out
    assert "shown once" in out and "nxk_" in out
    key_id = out.splitlines()[0].split(": ")[1]
    assert main(["keys", "list", "--db", db]) == 0
    assert main(["keys", "revoke", key_id, "--db", db]) == 0


def test_admin_and_sso_info(capsys):
    assert main(["admin"]) == 0
    assert main(["sso"]) == 0
    assert main(["sso", "--provider", "google"]) == 0
    assert main(["sso", "--provider", "nope"]) == 2  # usage: unknown provider
    assert "AdminSite" in capsys.readouterr().out
