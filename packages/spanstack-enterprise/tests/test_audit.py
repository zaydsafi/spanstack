# Milestone 11 audit: hash chain, tamper detection, prune anchor, GDPR.
import asyncio
import json
import sqlite3

import pytest
from spanstack_enterprise.audit import (
    AuditLog,
    AuditMiddleware,
    ConsentStore,
    audit_change,
    compliance_report,
    erase_user,
    export_user_data,
)


def test_record_query_export_and_verify():
    log = AuditLog()
    log.record("ada", "login", "session", tenant="acme", ip="10.0.0.1", at=100)
    log.record("ada", "update", "user:1", tenant="acme", at=200, details={"field": "name"})
    log.record("bob", "login", "session", result="failure", tenant="globex", at=300)
    assert log.verify() == (True, None)
    assert [e["action"] for e in log.entries(actor="ada")] == ["login", "update"]
    assert len(log.entries(tenant="acme")) == 2
    assert len(log.entries(since=150, until=250)) == 1
    assert len(log.entries(limit=2)) == 2
    exported = json.loads(log.export("json"))
    assert len(exported) == 3 and exported[0]["actor"] == "ada"
    csv_text = log.export("csv")
    assert csv_text.splitlines()[0].startswith("id,at,actor,action")
    assert "bob" in csv_text
    with pytest.raises(ValueError):
        log.export("xml")


def test_tamper_detection_via_direct_sql(tmp_path):
    path = tmp_path / "audit.sqlite3"
    log = AuditLog(path)
    log.record("ada", "login", "session", at=100)
    victim = log.record("ada", "transfer", "account:1", at=200, details={"amount": 10})
    log.record("ada", "logout", "session", at=300)
    assert log.verify() == (True, None)
    # Attacker edits history directly in the database.
    conn = sqlite3.connect(path)
    conn.execute(
        "UPDATE audit_log SET details=? WHERE id=?", (json.dumps({"amount": 1000000}), victim["id"])
    )
    conn.commit()
    conn.close()
    ok, bad_id = log.verify()
    assert ok is False and bad_id == victim["id"]


def test_deletion_detection(tmp_path):
    path = tmp_path / "audit.sqlite3"
    log = AuditLog(path)
    log.record("ada", "a", "r", at=100)
    middle = log.record("ada", "b", "r", at=200)
    log.record("ada", "c", "r", at=300)
    conn = sqlite3.connect(path)
    conn.execute("DELETE FROM audit_log WHERE id=?", (middle["id"],))
    conn.commit()
    conn.close()
    ok, _ = log.verify()
    assert ok is False


def test_prune_before_anchor_keeps_chain_valid():
    log = AuditLog()
    for i in range(5):
        log.record("ada", f"event{i}", "r", at=100 + i * 100)
    exported = log.prune_before(350)  # prunes at=100,200,300
    assert len(json.loads(exported)) == 3
    remaining = log.entries()
    assert remaining[0]["action"] == "audit.anchor"
    assert remaining[0]["details"]["pruned_count"] == 3
    assert [e["action"] for e in remaining[1:]] == ["event3", "event4"]
    assert log.verify() == (True, None)
    # New entries chain onto the pruned log correctly.
    log.record("ada", "event5", "r", at=600)
    assert log.verify() == (True, None)
    assert log.prune_before(10) == ""  # nothing to prune


def test_audit_middleware_records_request():
    log = AuditLog()

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 201, "headers": []})
        await send({"type": "http.response.body", "body": b"created"})

    class FakeTenant:
        slug = "acme"

    wrapped = AuditMiddleware(app, log)
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/users",
        "headers": [(b"x-actor", b"ada"), (b"user-agent", b"test-agent")],
        "client": ("10.0.0.9", 443),
        "state": {"tenant": FakeTenant()},
    }

    async def receive():
        return {"type": "http.request"}

    async def send(message):
        pass

    asyncio.run(wrapped(scope, receive, send))
    entries = log.entries()
    assert len(entries) == 1
    entry = entries[0]
    assert entry["actor"] == "ada" and entry["action"] == "http.post"
    assert entry["resource"] == "/users" and entry["tenant"] == "acme"
    assert entry["ip"] == "10.0.0.9" and entry["details"] == {"status": 201}
    assert log.verify() == (True, None)


def test_audit_change_redacts_sensitive():
    log = AuditLog()
    entry = audit_change(
        log,
        "ada",
        "user:1",
        {"name": "Ada", "password": "old-secret", "age": 30},
        {"name": "Ada Lovelace", "password": "new-secret", "age": 30},
        sensitive_fields=["password"],
        tenant="acme",
    )
    assert entry is not None
    diff = entry["details"]["diff"]
    assert diff["name"] == {"before": "Ada", "after": "Ada Lovelace"}
    assert diff["password"] == {"before": "***", "after": "***"}
    assert "secret" not in json.dumps(entry)
    assert audit_change(log, "ada", "user:1", {"a": 1}, {"a": 1}) is None


def test_gdpr_consent_export_erasure():
    consents = ConsentStore()
    assert not consents.has("u1", "marketing")
    consents.record("u1", "marketing")
    assert consents.has("u1", "marketing")
    consents.withdraw("u1", "marketing")
    assert not consents.has("u1", "marketing")
    assert len(consents.for_user("u1")) == 1

    bundle = export_user_data(
        "u1",
        {
            "profile": lambda uid: {"id": uid, "name": "Ada"},
            "orders": [{"id": 1}, {"id": 2}],
        },
    )
    assert bundle["user_id"] == "u1"
    assert bundle["data"]["profile"]["name"] == "Ada"
    assert len(bundle["data"]["orders"]) == 2

    erased = []

    def boom(uid):
        raise RuntimeError("store unavailable")

    report = erase_user(
        "u1",
        {
            "profile": lambda uid: erased.append(uid) or "anonymized",
            "billing": boom,
        },
    )
    assert erased == ["u1"]
    assert report["sources"]["profile"]["status"] == "erased"
    assert report["sources"]["billing"]["status"] == "error"
    assert report["complete"] is False


def test_compliance_report_disclaimer():
    report = compliance_report(
        {
            "mfa_enabled": True,
            "audit_log": {"passed": True, "evidence": "hash-chained log"},
            "sso": False,
        }
    )
    assert report["passed"] == 2 and report["failed"] == 1 and report["total"] == 3
    assert report["controls"]["audit_log"]["evidence"] == "hash-chained log"
    assert "not a certification" in report["disclaimer"]
