import sqlite3
import tarfile

import pytest
from spanstack_cli import deploy


def test_generators_have_no_secret_values_and_lint_clean(tmp_path):
    result = deploy.generate_all(tmp_path / "bundle", "myapp", "registry.example.com/myapp:1.2.3")
    assert "Dockerfile" in result["files"]
    assert "k8s/deployment.yaml" in result["files"]
    assert "helm/myapp/Chart.yaml" in result["files"]
    check = deploy.check_deployment(tmp_path / "bundle")
    assert check["ok"], check["issues"]
    assert check["files_checked"] >= 20


def test_dockerfile_rules():
    text = deploy.generate_dockerfile("app")
    assert deploy.validate_dockerfile(text) == []
    assert "USER 10001" in text and "HEALTHCHECK" in text
    bad = "FROM python\nCMD python app.py\n"
    codes = {i["code"] for i in deploy.validate_dockerfile(bad)}
    assert {"docker-root", "docker-no-healthcheck", "docker-unpinned"} <= codes


def test_kubernetes_consistent_with_m11_shape():
    manifests = deploy.generate_kubernetes("app", "img/app:1.0.0")
    dep = manifests["deployment"]
    assert "/health/live" in dep and "/health/ready" in dep
    assert "secretKeyRef" in dep and "runAsNonRoot: true" in dep
    assert "limits:" in dep
    for text in manifests.values():
        assert deploy.yaml_sanity_check(text) == []


def test_check_deployment_catches_secret_and_unpinned(tmp_path):
    (tmp_path / "bad.yaml").write_text(
        "apiVersion: v1\nkind: ConfigMap\ndata:\n"
        '  password: "' + "hunter2" + 'hunter2"\n  image: myapp:latest\n'
    )
    check = deploy.check_deployment(tmp_path)
    assert not check["ok"]
    codes = {i["code"] for i in check["issues"]}
    assert "secret-value" in codes and "image-unpinned" in codes


def test_env_validation_and_config_diff_redacts_secrets():
    issues = deploy.validate_env({"APP_ENV": "production"}, production=True)
    assert {i["key"] for i in issues} >= {"SECRET_KEY", "DATABASE_URL"}
    ok = {
        "APP_ENV": "production",
        "SECRET_KEY": "x" * 40,
        "DATABASE_URL": "postgres://u:p@h/db",
        "ALLOWED_HOSTS": "a.com",
    }
    assert deploy.validate_env(ok, production=True) == []
    diff = deploy.config_diff(
        {"APP_ENV": "development", "SECRET_KEY": "a" * 40},
        {"APP_ENV": "production", "SECRET_KEY": "b" * 40},
    )
    assert diff["changed"][0]["key"] == "APP_ENV"
    assert diff["secrets_present"]["SECRET_KEY"] == {"dev": True, "prod": True}
    assert "a" * 40 not in str(diff)


def test_rollout_and_plan():
    plan = deploy.rollout_plan("canary", new_image="app:2")
    assert any("25%" in s for s in plan["steps"]) and plan["rollback"]
    assert deploy.rollout_plan("blue-green")["strategy"] == "blue-green"
    with pytest.raises(ValueError):
        deploy.rollout_plan("big-bang")


def test_backup_round_trip_with_sqlite(tmp_path):
    src = tmp_path / "data"
    src.mkdir()
    (src / "notes.txt").write_text("hello")
    con = sqlite3.connect(src / "app.sqlite3")
    con.execute("CREATE TABLE t (v TEXT)")
    con.execute("INSERT INTO t VALUES ('row1')")
    con.commit()
    con.close()
    archive = tmp_path / "backup.tar.gz"
    made = deploy.create_backup([src], archive, base_dir=tmp_path)
    assert len(made["entries"]) == 2
    assert all(e["sha256"] for e in made["entries"])
    dest = tmp_path / "restored"
    result = deploy.restore_backup(archive, dest)
    assert result["verified"] == 2
    assert (dest / "data" / "notes.txt").read_text() == "hello"
    con = sqlite3.connect(dest / "data" / "app.sqlite3")
    assert con.execute("SELECT v FROM t").fetchone() == ("row1",)
    con.close()
    with pytest.raises(FileExistsError):
        deploy.restore_backup(archive, dest)


def test_restore_refuses_traversal(tmp_path):
    evil = tmp_path / "evil.tar.gz"
    import io
    import json

    manifest = json.dumps(
        {
            "format": "spanstack-backup/1",
            "entries": [{"path": "../evil.txt", "kind": "file", "size": 3, "sha256": "0" * 64}],
        }
    ).encode()
    with tarfile.open(evil, "w:gz") as tar:
        for name, data in (("manifest.json", manifest), ("../evil.txt", b"bad")):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    with pytest.raises(ValueError, match="traversal"):
        deploy.restore_backup(evil, tmp_path / "out")
    assert not (tmp_path / "evil.txt").exists()
