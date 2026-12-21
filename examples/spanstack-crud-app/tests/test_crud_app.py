# Tests for the Spanstack Tasks CRUD example (auth + tasks + isolation).
# Run: uv run pytest examples/spanstack-crud-app/tests -q
from __future__ import annotations

import itertools
import os
import sys
from pathlib import Path
from urllib.parse import quote

import pytest

os.environ.setdefault("SPANSTACK_AUTH_SECRET", "crud-app-module-test-secret")

from spanstack_http import TestClient  # noqa: E402

_EXAMPLE_DIR = Path(__file__).resolve().parents[1]
if str(_EXAMPLE_DIR) not in sys.path:
    sys.path.insert(0, str(_EXAMPLE_DIR))

# The example package is named ``app`` (MVC convention); evict another
# project's ``app`` package (e.g. in the full test suite) so
# ``app.controllers.main`` resolves to this example.
_existing_app = sys.modules.get("app")
if _existing_app is not None:
    _paths = [Path(p) for p in getattr(_existing_app, "__path__", [])]
    if _EXAMPLE_DIR / "app" not in _paths:
        for _name in [n for n in sys.modules if n == "app" or n.startswith("app.")]:
            del sys.modules[_name]

from app.controllers.main import create_app as _create_app  # noqa: E402

_counter = itertools.count(1)


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    app = _create_app(
        f"sqlite:///{tmp_path / 'tasks.sqlite3'}",
        secret="crud-app-test-secret",
        env="development",
        seed_demo=False,
    )
    return TestClient(app)


def _register(client: TestClient) -> dict:
    n = next(_counter)
    response = client.post(
        "/api/auth/register",
        json_data={
            "name": f"User {n}",
            "email": f"crud-user{n}@example.com",
            "password": "secret-password",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


def _auth(data: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {data['access_token']}"}


def _create(client: TestClient, data: dict, **overrides: object) -> dict:
    payload: dict[str, object] = {"title": "Write tests", "priority": "high"}
    payload.update(overrides)
    response = client.post("/api/tasks", json_data=payload, headers=_auth(data))
    assert response.status_code == 201, response.text
    return response.json()["data"]["task"]


def test_health_frontend_and_sdk_serving(client: TestClient) -> None:
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["data"]["status"] == "ok"
    assert health.headers.get("x-content-type-options") == "nosniff"

    index = client.get("/")
    assert index.status_code == 200
    assert "Spanstack" in index.text
    assert "Tasks" in index.text
    # .spans view rendered through ViewEngine, assets from public/.
    assert "@view" not in index.text and "@extends" not in index.text
    assert client.get("/styles.css").status_code == 200
    assert "text/css" in client.get("/styles.css").headers.get("content-type", "")
    assert client.get("/main.js").status_code == 200
    assert "javascript" in client.get("/main.js").headers.get("content-type", "")

    sdk = client.get("/sdk/client/src/index.js")
    assert sdk.status_code == 200
    assert "createClient" in sdk.text
    assert client.get("/sdk/../app/controllers/main.py").status_code == 404


def test_auth_flow_register_login_refresh_logout(client: TestClient) -> None:
    data = _register(client)
    assert data["token_type"] == "bearer"
    assert "password" not in str(data["user"]).lower()

    me = client.get("/api/auth/me", headers=_auth(data))
    assert me.status_code == 200
    assert me.json()["data"]["user"]["id"] == data["user"]["id"]

    bad = client.post(
        "/api/auth/login",
        json_data={"email": data["user"]["email"], "password": "wrong-password"},
    )
    assert bad.status_code == 401

    login = client.post(
        "/api/auth/login",
        json_data={"email": data["user"]["email"], "password": "secret-password"},
    )
    assert login.status_code == 200
    tokens = login.json()["data"]

    refreshed = client.post(
        "/api/auth/refresh", json_data={"refresh_token": tokens["refresh_token"]}
    )
    assert refreshed.status_code == 200
    rotated = refreshed.json()["data"]
    assert rotated["refresh_token"] != tokens["refresh_token"]

    # Rotated-out refresh token must no longer work (reuse protection).
    reuse = client.post("/api/auth/refresh", json_data={"refresh_token": tokens["refresh_token"]})
    assert reuse.status_code in (400, 401)

    logout = client.post(
        "/api/auth/logout",
        json_data={"refresh_token": rotated["refresh_token"]},
        headers={"Authorization": f"Bearer {rotated['access_token']}"},
    )
    assert logout.status_code == 200
    assert logout.json()["data"]["logged_out"] is True


def test_unauthenticated_requests_rejected(client: TestClient) -> None:
    assert client.get("/api/tasks").status_code == 401
    assert client.post("/api/tasks", json_data={"title": "x"}).status_code == 401
    assert client.get("/api/tasks/1").status_code == 401
    assert client.delete("/api/tasks/1").status_code == 401
    bogus = client.get("/api/tasks", headers={"Authorization": "Bearer not-a-token"})
    assert bogus.status_code == 401


def test_task_crud_lifecycle(client: TestClient) -> None:
    data = _register(client)
    task = _create(
        client,
        data,
        title="Build the app",
        description="With Spanstack",
        status="todo",
        due_date="2030-01-15",
    )
    assert task["status"] == "todo"
    assert task["priority"] == "high"
    assert task["due_date"] == "2030-01-15"
    assert task["created_at"] and task["updated_at"]
    assert "owner_id" not in task

    shown = client.get(f"/api/tasks/{task['id']}", headers=_auth(data))
    assert shown.status_code == 200
    assert shown.json()["data"]["task"]["title"] == "Build the app"

    updated = client.put(
        f"/api/tasks/{task['id']}",
        json_data={
            "title": "Build the app v2",
            "description": "Updated",
            "status": "in_progress",
            "priority": "medium",
            "due_date": None,
        },
        headers=_auth(data),
    )
    assert updated.status_code == 200
    assert updated.json()["data"]["task"]["status"] == "in_progress"
    assert updated.json()["data"]["task"]["due_date"] is None

    patched = client.patch(
        f"/api/tasks/{task['id']}", json_data={"priority": "low"}, headers=_auth(data)
    )
    assert patched.status_code == 200
    assert patched.json()["data"]["task"]["priority"] == "low"
    assert patched.json()["data"]["task"]["title"] == "Build the app v2"

    toggled = client.post(f"/api/tasks/{task['id']}/toggle", json_data={}, headers=_auth(data))
    assert toggled.json()["data"]["task"]["status"] == "done"
    toggled = client.post(f"/api/tasks/{task['id']}/toggle", json_data={}, headers=_auth(data))
    assert toggled.json()["data"]["task"]["status"] == "todo"

    deleted = client.delete(f"/api/tasks/{task['id']}", headers=_auth(data))
    assert deleted.status_code == 200
    assert client.get(f"/api/tasks/{task['id']}", headers=_auth(data)).status_code == 404


def test_owner_isolation(client: TestClient) -> None:
    alice = _register(client)
    bob = _register(client)
    task = _create(client, alice, title="Alice only")

    bob_list = client.get("/api/tasks", headers=_auth(bob))
    assert bob_list.json()["data"]["tasks"] == []
    assert client.get(f"/api/tasks/{task['id']}", headers=_auth(bob)).status_code == 404
    assert (
        client.put(
            f"/api/tasks/{task['id']}", json_data={"title": "Hijacked"}, headers=_auth(bob)
        ).status_code
        == 404
    )
    assert (
        client.patch(
            f"/api/tasks/{task['id']}", json_data={"status": "done"}, headers=_auth(bob)
        ).status_code
        == 404
    )
    assert (
        client.post(f"/api/tasks/{task['id']}/toggle", json_data={}, headers=_auth(bob)).status_code
        == 404
    )
    assert client.delete(f"/api/tasks/{task['id']}", headers=_auth(bob)).status_code == 404

    # Alice's task is untouched; mass-assigning owner_id is ignored.
    mine = client.get(f"/api/tasks/{task['id']}", headers=_auth(alice))
    assert mine.json()["data"]["task"]["title"] == "Alice only"
    sneaky = _create(client, bob, title="Bob task", owner_id=alice["user"]["id"])
    assert client.get(f"/api/tasks/{sneaky['id']}", headers=_auth(alice)).status_code == 404


def test_validation_errors(client: TestClient) -> None:
    data = _register(client)
    empty = client.post("/api/tasks", json_data={"title": "  "}, headers=_auth(data))
    assert empty.status_code == 422
    assert "title" in empty.json()["errors"]

    bad_status = client.post(
        "/api/tasks", json_data={"title": "x", "status": "nope"}, headers=_auth(data)
    )
    assert bad_status.status_code == 422
    assert "status" in bad_status.json()["errors"]

    bad_date = client.post(
        "/api/tasks", json_data={"title": "x", "due_date": "not-a-date"}, headers=_auth(data)
    )
    assert bad_date.status_code == 422
    assert "due_date" in bad_date.json()["errors"]

    long_title = client.post("/api/tasks", json_data={"title": "x" * 121}, headers=_auth(data))
    assert long_title.status_code == 422

    bad_filter = client.get("/api/tasks?status=nope", headers=_auth(data))
    assert bad_filter.status_code == 422
    assert "status" in bad_filter.json()["errors"]


def test_search_filter_sort_pagination(client: TestClient) -> None:
    data = _register(client)
    _create(client, data, title="Buy milk", priority="low", status="todo")
    _create(client, data, title="Buy tickets", description="Flight to Kabul", priority="high")
    _create(client, data, title="100%_done!", priority="medium", status="done")
    _create(client, data, title="1000 done", priority="medium", status="done")

    search = client.get("/api/tasks?search=kabul", headers=_auth(data))
    titles = [t["title"] for t in search.json()["data"]["tasks"]]
    assert titles == ["Buy tickets"]

    # LIKE wildcards in search text match literally, not as patterns.
    literal = client.get(f"/api/tasks?search={quote('100%_done!')}", headers=_auth(data))
    assert [t["title"] for t in literal.json()["data"]["tasks"]] == ["100%_done!"]

    # Injection attempt is just search text.
    injection = client.get(
        f"/api/tasks?search={quote(chr(39) + ' OR 1=1 --')}", headers=_auth(data)
    )
    assert injection.status_code == 200
    assert injection.json()["data"]["tasks"] == []

    filtered = client.get("/api/tasks?status=done&priority=medium", headers=_auth(data))
    assert filtered.json()["data"]["pagination"]["total"] == 2

    page1 = client.get("/api/tasks?per_page=2&page=1&sort=title_asc", headers=_auth(data))
    body = page1.json()["data"]
    assert body["pagination"] == {
        "total": 4,
        "page": 1,
        "per_page": 2,
        "pages": 2,
        "has_next": True,
        "has_previous": False,
    }
    assert [t["title"] for t in body["tasks"]] == ["100%_done!", "1000 done"]

    page2 = client.get("/api/tasks?per_page=2&page=2&sort=title_asc", headers=_auth(data))
    assert [t["title"] for t in page2.json()["data"]["tasks"]] == ["Buy milk", "Buy tickets"]


def test_persistence_across_app_restart(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'persist.sqlite3'}"
    first = TestClient(
        _create_app(db_url, secret="persist-secret", env="development", seed_demo=False)
    )
    data = _register(first)
    task = _create(first, data, title="Survives restart")

    # A brand-new app instance on the same database file (server restart).
    second = TestClient(
        _create_app(db_url, secret="persist-secret", env="development", seed_demo=False)
    )
    login = second.post(
        "/api/auth/login",
        json_data={"email": data["user"]["email"], "password": "secret-password"},
    )
    assert login.status_code == 200
    listed = second.get("/api/tasks", headers=_auth(login.json()["data"]))
    assert [t["id"] for t in listed.json()["data"]["tasks"]] == [task["id"]]
