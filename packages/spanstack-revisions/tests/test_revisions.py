# spanstack-revisions: snapshots, diffs, restore, blame, retention, stores.
from datetime import UTC, datetime, timedelta

import pytest
from spanstack_revisions import (
    MISSING,
    RetentionPolicy,
    Revision,
    RevisionError,
    RevisionNotFoundError,
    Revisions,
    SQLiteRevisionStore,
    diff_records,
    text_diff,
)

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def make() -> Revisions:
    rev = Revisions()
    rev.record(
        "post",
        1,
        {"title": "Hello", "body": "line1\nline2", "tags": ["a"]},
        author="ada",
        message="create",
        timestamp=T0,
    )
    rev.record(
        "post",
        1,
        {
            "title": "Hello world",
            "body": "line1\nline2\nline3",
            "tags": ["a", "b"],
            "status": "draft",
        },
        author="bob",
        message="edit",
        timestamp=T0 + timedelta(hours=1),
    )
    rev.record(
        "post",
        1,
        {"title": "Hello world", "body": "line1\nline2\nline3"},
        author="ada",
        message="trim",
        timestamp=T0 + timedelta(hours=2),
    )
    return rev


def test_record_assigns_versions_and_metadata():
    rev = make()
    latest = rev.latest("post", 1)
    assert latest.version == 3
    assert latest.author == "ada"
    assert latest.message == "trim"
    assert latest.timestamp == T0 + timedelta(hours=2)
    assert rev.count("post", "1") == 3  # int/str ids are the same entity
    assert rev.current("post", 1)["title"] == "Hello world"


def test_versions_are_per_entity():
    rev = make()
    other = rev.record("post", 2, {"title": "Other"}, author="ada")
    page = rev.record("page", 1, {"title": "Page"}, author="ada")
    assert (other.version, page.version) == (1, 1)
    assert rev.entities() == [("page", "1"), ("post", "1"), ("post", "2")]
    assert rev.entities("post") == [("post", "1"), ("post", "2")]


def test_deep_copy_isolation_on_write():
    rev = Revisions()
    data = {"nested": {"count": 1}, "items": [1, 2]}
    rev.record("thing", "x", data, author="ada")
    data["nested"]["count"] = 99
    data["items"].append(3)
    assert rev.current("thing", "x") == {"nested": {"count": 1}, "items": [1, 2]}


def test_deep_copy_isolation_on_read():
    rev = make()
    snapshot = rev.get("post", 1, 1).snapshot()
    snapshot["tags"].append("hacked")
    snapshot["title"] = "hacked"
    again = rev.get("post", 1, 1)
    assert again.data == {"title": "Hello", "body": "line1\nline2", "tags": ["a"]}
    current = rev.current("post", 1)
    current["title"] = "hacked"
    assert rev.current("post", 1)["title"] == "Hello world"
    history = rev.history("post", 1)
    history[0].data["title"] = "hacked"  # mutating a returned revision's dict
    assert rev.latest("post", 1).data["title"] == "Hello world"


def test_record_rejects_non_dict_and_empty_entity():
    rev = Revisions()
    with pytest.raises(RevisionError):
        rev.record("post", 1, ["not", "a", "dict"])  # type: ignore[arg-type]
    with pytest.raises(RevisionError):
        rev.record("", 1, {})
    with pytest.raises(RevisionError):
        rev.record("post", "  ", {})


def test_missing_entity_and_version_raise():
    rev = make()
    with pytest.raises(RevisionNotFoundError):
        rev.latest("post", 404)
    with pytest.raises(RevisionNotFoundError):
        rev.get("post", 1, 99)
    with pytest.raises(RevisionNotFoundError):
        rev.restore("post", 1, 99)


def test_diff_added_removed_changed():
    rev = make()
    diff = rev.diff("post", 1, 1, 2)
    assert diff.added == {"status": "draft"}
    assert diff.removed == {}
    assert diff.changed["title"] == ("Hello", "Hello world")
    assert diff.changed["tags"] == (["a"], ["a", "b"])
    assert bool(diff) and len(diff) == 4
    back = rev.diff("post", 1, 2, 3)
    assert back.removed == {"tags": ["a", "b"], "status": "draft"}
    assert rev.diff("post", 1, 3).is_empty  # to latest == itself


def test_diff_records_nested_dotted_paths():
    diff = diff_records(
        {"address": {"city": "Kabul", "zip": "1001"}, "name": "A"},
        {"address": {"city": "Herat", "extra": True}, "name": "A"},
    )
    assert diff.changed == {"address.city": ("Kabul", "Herat")}
    assert diff.added == {"address.extra": True}
    assert diff.removed == {"address.zip": "1001"}
    assert diff.to_dict()["changes"][0]["field"] == "address.city"


def test_diff_values_are_copies():
    diff = diff_records({"a": [1]}, {"a": [1, 2], "b": {"x": 1}})
    diff.added["b"]["x"] = 99
    assert diff.added == {"b": {"x": 1}}


def test_text_diff_unified():
    out = text_diff("one\ntwo\nthree\n", "one\nTWO\nthree\nfour\n")
    assert "--- before" in out and "+++ after" in out
    assert "-two" in out and "+TWO" in out and "+four" in out
    assert text_diff("same", "same") == ""


def test_diff_text_field_between_versions():
    rev = make()
    out = rev.diff_text("post", 1, "body", 1, 2)
    assert "--- body v1" in out and "+++ body v2" in out
    assert "+line3" in out
    assert rev.diff_text("post", 1, "missing-field", 1, 1) == ""


def test_restore_creates_new_revision():
    rev = make()
    restored = rev.restore("post", 1, 1, author="carol")
    assert restored.version == 4
    assert restored.restored_from == 1
    assert restored.message == "Restore v1"
    assert restored.data["title"] == "Hello"
    assert rev.count("post", 1) == 4  # history kept, nothing rewritten
    assert rev.get("post", 1, 3).data["title"] == "Hello world"
    custom = rev.restore("post", 1, 2, author="carol", message="bring back draft")
    assert custom.message == "bring back draft" and custom.restored_from == 2


def test_history_pagination_and_order():
    rev = Revisions()
    for i in range(1, 8):
        rev.record("post", 1, {"n": i}, author="ada")
    assert [r.version for r in rev.history("post", 1)] == [7, 6, 5, 4, 3, 2, 1]
    assert [r.version for r in rev.history("post", 1, descending=False)] == list(range(1, 8))
    page = rev.history("post", 1, limit=3, offset=3)
    assert [r.version for r in page] == [4, 3, 2]
    assert rev.history("post", 1, limit=0) == []
    assert rev.history("post", 1, offset=99) == []
    with pytest.raises(ValueError):
        rev.history("post", 1, limit=-1)


def test_blame_single_field():
    rev = make()
    title = rev.blame("post", 1, "title")
    assert (title.version, title.author, title.value) == (2, "bob", "Hello world")
    body = rev.blame("post", 1, "body")
    assert body.version == 2  # v3 kept body unchanged, so bob still owns it
    status = rev.blame("post", 1, "status")
    assert status.removed and status.version == 3 and status.author == "ada"
    assert status.value is MISSING
    with pytest.raises(RevisionNotFoundError):
        rev.blame("post", 1, "never-existed")


def test_blame_all_fields_includes_removed():
    rev = make()
    blame = rev.blame("post", 1)
    assert set(blame) == {"title", "body", "tags", "status"}
    assert blame["tags"].removed and blame["tags"].version == 3
    assert blame["title"].to_dict()["value"] == "Hello world"
    assert blame["status"].to_dict()["removed"] is True


def test_blame_nested_dotted_field():
    rev = Revisions()
    rev.record("user", 1, {"address": {"city": "Kabul"}}, author="ada")
    rev.record("user", 1, {"address": {"city": "Herat"}}, author="bob")
    entry = rev.blame("user", 1, "address.city")
    assert (entry.author, entry.value, entry.version) == ("bob", "Herat", 2)


def test_field_history():
    rev = make()
    entries = rev.field_history("post", 1, "status")
    assert [(e.version, e.kind, e.author) for e in entries] == [
        (2, "added", "bob"),
        (3, "removed", "ada"),
    ]
    assert entries[0].old is MISSING and entries[0].new == "draft"
    assert rev.field_history("post", 1, "nope") == []


def test_retention_keep_last():
    rev = Revisions()
    for i in range(1, 11):
        rev.record("post", 1, {"n": i}, author="ada")
    results = rev.prune("post", 1, policy=RetentionPolicy(keep_last=3))
    assert results[0].removed_versions == (1, 2, 3, 4, 5, 6, 7)
    assert [r.version for r in rev.history("post", 1)] == [10, 9, 8]
    # Version numbers are never reused after pruning.
    assert rev.record("post", 1, {"n": 11}).version == 11


def test_retention_keep_days_and_latest_always_kept():
    rev = Revisions()
    for days in (40, 30, 20, 1):
        rev.record("post", 1, {"age": days}, timestamp=T0 - timedelta(days=days))
    rev.prune("post", 1, policy=RetentionPolicy(keep_days=7), now=T0)
    assert [r.version for r in rev.history("post", 1, descending=False)] == [4]
    # Even when everything is old, the latest survives.
    rev2 = Revisions()
    rev2.record("post", 1, {"n": 1}, timestamp=T0 - timedelta(days=365))
    rev2.record("post", 1, {"n": 2}, timestamp=T0 - timedelta(days=364))
    rev2.prune(policy=RetentionPolicy(keep_days=1), now=T0)
    assert rev2.current("post", 1) == {"n": 2}
    assert rev2.count("post", 1) == 1


def test_retention_combined_rules_protect_either_way():
    rev = Revisions()
    for i in range(5):  # all recent, but keep_last=2 alone would drop 3
        rev.record("post", 1, {"n": i}, timestamp=T0 - timedelta(hours=i))
    rev.prune("post", 1, policy=RetentionPolicy(keep_last=2, keep_days=30), now=T0)
    assert rev.count("post", 1) == 5  # keep_days protects them all


def test_retention_auto_prune_on_record():
    rev = Revisions(retention=RetentionPolicy(keep_last=2))
    for i in range(5):
        rev.record("post", 1, {"n": i})
    assert [r.version for r in rev.history("post", 1)] == [5, 4]
    with pytest.raises(ValueError):
        RetentionPolicy()
    with pytest.raises(ValueError):
        RetentionPolicy(keep_last=0)


def test_prune_all_entities_and_missing_policy():
    rev = make()
    rev.record("page", 9, {"title": "P"})
    results = rev.prune(policy=RetentionPolicy(keep_last=1))
    assert {(r.entity_type, r.entity_id) for r in results} == {("post", "1"), ("page", "9")}
    assert rev.count("post", 1) == 1
    with pytest.raises(RevisionError):
        Revisions().prune()


def test_sqlite_store_roundtrip_and_persistence(tmp_path):
    path = tmp_path / "revisions.db"
    with SQLiteRevisionStore(path) as store:
        rev = Revisions(store)
        rev.record(
            "post",
            1,
            {"title": "Hi", "nested": {"n": [1, 2]}},
            author="ada",
            message="create",
            timestamp=T0,
        )
        rev.record("post", 1, {"title": "Hi2"}, author="bob")
    reopened = Revisions(SQLiteRevisionStore(path))
    assert reopened.count("post", 1) == 2
    first = reopened.get("post", 1, 1)
    assert first.data == {"title": "Hi", "nested": {"n": [1, 2]}}
    assert first.timestamp == T0
    assert reopened.record("post", 1, {"title": "Hi3"}).version == 3
    reopened.store.close()


def test_sqlite_store_deep_copy_isolation_and_prune(tmp_path):
    rev = Revisions(SQLiteRevisionStore(tmp_path / "r.db"))
    data = {"items": [1]}
    rev.record("thing", "x", data)
    data["items"].append(2)
    snapshot = rev.current("thing", "x")
    snapshot["items"].append(99)
    assert rev.current("thing", "x") == {"items": [1]}
    for i in range(4):
        rev.record("thing", "x", {"items": [i]})
    rev.prune("thing", "x", policy=RetentionPolicy(keep_last=1))
    assert rev.count("thing", "x") == 1
    assert rev.record("thing", "x", {"items": []}).version == 6  # no reuse
    rev.store.close()


def test_sqlite_store_rejects_non_json_data(tmp_path):
    rev = Revisions(SQLiteRevisionStore(tmp_path / "r.db"))
    with pytest.raises(RevisionError):
        rev.record("thing", "x", {"when": T0})  # datetime is not JSON
    assert rev.count("thing", "x") == 0
    rev.store.close()


def test_revision_to_dict_roundtrip():
    rev = make()
    original = rev.get("post", 1, 2)
    clone = Revision.from_dict(original.to_dict())
    assert clone == original
    payload = original.to_dict()
    payload["data"]["title"] = "hacked"
    assert original.data["title"] == "Hello world"


def test_clock_injection_and_naive_timestamp():
    rev = Revisions(clock=lambda: datetime(2026, 5, 1, 12, 0))  # naive = UTC
    revision = rev.record("post", 1, {"n": 1})
    assert revision.timestamp == datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
