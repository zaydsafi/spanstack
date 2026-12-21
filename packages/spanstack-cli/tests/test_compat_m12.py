from spanstack_cli import compat

CHANGELOG = """# Changelog

## 0.12.0-alpha — Next

- Removed the old thing; migration required.
- Added a feature.

## 0.11.0-alpha — Enterprise

- SAML is a SUBSET; live IdP NOT VERIFIED.

## 0.10.0-alpha — Runtime

- Renamed a command.
"""


def test_matrix_statuses_and_rendering():
    matrix = compat.compatibility_matrix()
    assert matrix and all(r["status"] in compat.STATUSES for r in matrix)
    cats = {r["category"] for r in matrix}
    assert {"Python", "Database", "Frontend", "AI provider", "Studio browser", "Deployment"} <= cats
    md = compat.render_compatibility_markdown()
    assert "TESTED-MOCK" in md and "LTS: PLANNED" in md
    # Honesty anchors: PG live-tested 2026-12-21; MySQL/AI/k8s must not claim TESTED.
    by_item = {r["item"]: r["status"] for r in matrix}
    assert by_item["PostgreSQL (psycopg, optional)"] == "TESTED"
    assert by_item["MySQL/MariaDB (pymysql, optional)"] == "SUBSET"
    assert by_item["Kubernetes manifests / Helm chart"] == "STRUCTURAL"


def test_upgrade_check(tmp_path):
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(CHANGELOG)
    result = compat.upgrade_check("0.10.0-alpha", "0.12.0-alpha", changelog)
    assert result["releases"] == ["0.11.0-alpha", "0.12.0-alpha"]
    notes = " ".join(n["note"] for n in result["breaking_notes"])
    assert "Removed the old thing" in notes
    assert "NOT VERIFIED" in notes
    same = compat.upgrade_check("0.12.0-alpha", "0.12.0-alpha", changelog)
    assert same["releases"] == [] and same["breaking_notes"] == []
