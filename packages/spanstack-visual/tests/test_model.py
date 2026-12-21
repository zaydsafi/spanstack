# Document model: validation paths, migration, patch ops, undo/redo.
import copy

import pytest
from spanstack_visual import (
    DocumentHistory,
    VisualError,
    apply_patch,
    export_json,
    find_node,
    import_json,
    make_node,
    make_snapshot,
    migrate_project,
    new_project,
    validate_project,
)


def test_new_project_blank_and_landing():
    blank = new_project("My Site")
    assert blank["id"] == "my-site"
    assert blank["schemaVersion"] == 1
    assert blank["theme"]["name"] == "spanstack-dark"
    assert blank["theme"]["tokens"]["colors"]["primary"] == "#6366F1"
    landing = new_project("Landing", "landing")
    types = [child["type"] for child in landing["pages"][0]["root"]["children"]]
    assert types == ["section", "section", "section"]
    with pytest.raises(VisualError, match="unknown template"):
        new_project("X", "nope")


def test_validation_error_paths():
    project = new_project("Site")
    broken = copy.deepcopy(project)
    broken["pages"][0]["root"]["children"][0]["type"] = "wat"
    with pytest.raises(VisualError, match=r"pages\[0\]\.root\.children\[0\]\.type"):
        validate_project(broken)
    broken = copy.deepcopy(project)
    broken["pages"][0]["route"] = "no-slash"
    with pytest.raises(VisualError, match=r"pages\[0\]\.route"):
        validate_project(broken)
    broken = copy.deepcopy(project)
    broken["pages"].append(copy.deepcopy(broken["pages"][0]))
    with pytest.raises(VisualError, match="duplicate page id"):
        validate_project(broken)
    broken = copy.deepcopy(project)
    root = broken["pages"][0]["root"]
    root["children"][0]["id"] = root["id"]
    with pytest.raises(VisualError, match="duplicate node id"):
        validate_project(broken)
    with pytest.raises(VisualError, match="pages"):
        validate_project({"id": "x", "name": "X", "pages": []})


def test_migration_v0_and_future_version():
    v0 = {
        "id": "old",
        "name": "Old",
        "page": {
            "id": "home",
            "name": "Home",
            "route": "/",
            "root": {"id": "r", "type": "section", "children": []},
        },
    }
    migrated = validate_project(v0)
    assert migrated["schemaVersion"] == 1
    assert migrated["pages"][0]["root"]["responsive"] == {"tablet": {}, "mobile": {}}
    assert migrate_project({"schemaVersion": 1})["schemaVersion"] == 1
    with pytest.raises(VisualError, match="unsupported schemaVersion 99"):
        validate_project({**v0, "schemaVersion": 99})


def test_import_export_json_round_trip():
    project = new_project("Round Trip", "landing")
    assert import_json(export_json(project)) == project
    with pytest.raises(VisualError, match="invalid project JSON"):
        import_json("{not json")


def _root(project):
    return project["pages"][0]["root"]


def test_patch_add_update_move_duplicate_delete():
    project = new_project("Patch")
    root = _root(project)
    container = root["children"][0]
    heading = container["children"][0]

    added = apply_patch(
        project,
        "home",
        {
            "kind": "add",
            "parentId": container["id"],
            "node": make_node("badge", {"text": "New"}),
            "index": 0,
        },
    )
    assert find_node(_root(added), container["id"])["children"][0]["type"] == "badge"
    # Pure: the input document is untouched.
    assert find_node(_root(project), container["id"])["children"][0]["type"] == "heading"

    updated = apply_patch(
        added,
        "home",
        {
            "kind": "update",
            "nodeId": heading["id"],
            "patch": {
                "props": {"text": "Changed"},
                "styles": {"color": "red"},
                "responsive": {"mobile": {"font-size": "1rem"}},
                "name": "Title",
            },
        },
    )
    node = find_node(_root(updated), heading["id"])
    assert node["props"]["text"] == "Changed"
    assert node["props"]["level"] == 1  # merged, not replaced
    assert node["responsive"]["mobile"] == {"font-size": "1rem"}
    assert node["name"] == "Title"

    duplicated = apply_patch(updated, "home", {"kind": "duplicate", "nodeId": heading["id"]})
    siblings = find_node(_root(duplicated), container["id"])["children"]
    assert [s["type"] for s in siblings].count("heading") == 2
    assert len({s["id"] for s in siblings}) == len(siblings)

    moved = apply_patch(
        duplicated,
        "home",
        {
            "kind": "move",
            "nodeId": heading["id"],
            "newParentId": root["id"],
            "index": 0,
        },
    )
    assert _root(moved)["children"][0]["id"] == heading["id"]

    deleted = apply_patch(moved, "home", {"kind": "delete", "nodeId": heading["id"]})
    assert find_node(_root(deleted), heading["id"]) is None


def test_patch_guards():
    project = new_project("Guards")
    root = _root(project)
    container = root["children"][0]
    with pytest.raises(VisualError, match="root cannot be deleted"):
        apply_patch(project, "home", {"kind": "delete", "nodeId": root["id"]})
    with pytest.raises(VisualError, match="into itself"):
        apply_patch(
            project,
            "home",
            {
                "kind": "move",
                "nodeId": container["id"],
                "newParentId": container["children"][0]["id"],
            },
        )
    with pytest.raises(VisualError, match="unknown node"):
        apply_patch(project, "home", {"kind": "delete", "nodeId": "nope"})
    with pytest.raises(VisualError, match="unknown page"):
        apply_patch(project, "nope", {"kind": "delete", "nodeId": root["id"]})
    with pytest.raises(VisualError, match="unknown patch op"):
        apply_patch(project, "home", {"kind": "explode"})
    locked = apply_patch(
        project, "home", {"kind": "update", "nodeId": container["id"], "patch": {"locked": True}}
    )
    with pytest.raises(VisualError, match="locked"):
        apply_patch(locked, "home", {"kind": "delete", "nodeId": container["id"]})
    unlocked = apply_patch(
        locked, "home", {"kind": "update", "nodeId": container["id"], "patch": {"locked": False}}
    )
    assert not find_node(_root(unlocked), container["id"]).get("locked")


def test_history_undo_redo_and_cap():
    history = DocumentHistory(new_project("One"), cap=3)
    assert not history.can_undo
    with pytest.raises(VisualError, match="nothing to undo"):
        history.undo()
    for name in ("Two", "Three", "Four"):
        doc = history.current
        doc["name"] = name
        history.push(doc)
    assert history.current["name"] == "Four"
    assert history.undo()["name"] == "Three"
    assert history.undo()["name"] == "Two"
    assert history.can_redo
    assert history.redo()["name"] == "Three"
    doc = history.current
    doc["name"] = "Five"
    history.push(doc)
    assert not history.can_redo


def test_snapshot_record():
    snapshot = make_snapshot(new_project("Snap"), name="v1")
    assert snapshot["name"] == "v1"
    assert snapshot["project"]["name"] == "Snap"
    assert len(snapshot["version"]) == 21
