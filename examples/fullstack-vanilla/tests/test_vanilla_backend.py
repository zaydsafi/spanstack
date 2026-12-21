# Contract tests for the fullstack-vanilla example backend.
#
# These run against the real spanstack-auth mount (register/login/refresh/me)
# plus the example's protected notes API, /sdk static serving and SPA
# fallback, using spanstack_http.TestClient. Run:
#   uv run pytest examples/fullstack-vanilla/tests -q
from __future__ import annotations

import importlib.util
import itertools
import os
import sys
from pathlib import Path

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("SPANSTACK_AUTH_SECRET", "vanilla-example-test-secret")

from spanstack_http import TestClient  # noqa: E402

_BACKEND = Path(__file__).resolve().parents[1] / "backend" / "app.py"
_spec = importlib.util.spec_from_file_location("fullstack_vanilla_app", _BACKEND)
assert _spec is not None and _spec.loader is not None
_module = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = _module
_spec.loader.exec_module(_module)

client = TestClient(_module.app)
_counter = itertools.count(1)


def _register() -> dict:
    n = next(_counter)
    response = client.post(
        "/api/auth/register",
        json_data={
            "name": f"User {n}",
            "email": f"user{n}@example.com",
            "password": "secret-password",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["success"] is True
    data = body["data"]
    assert data["token_type"] == "bearer"
    assert data["user"]["email"] == f"user{n}@example.com"
    assert data["user"]["roles"] == []
    assert data["user"]["email_verified"] is False
    return data


def _auth(data: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {data['access_token']}"}


def test_health_and_frontend_and_sdk_serving() -> None:
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["data"]["status"] == "ok"

    index = client.get("/")
    assert index.status_code == 200
    assert "Spanstack" in index.text

    spa = client.get("/some/client/route")
    assert spa.status_code == 200
    assert "Spanstack" in spa.text

    sdk = client.get("/sdk/client/src/index.js")
    assert sdk.status_code == 200
    assert "createClient" in sdk.text

    traversal = client.get("/sdk/../backend/app.py")
    assert traversal.status_code == 404


def test_auth_contract_login_refresh_me_logout() -> None:
    data = _register()

    me = client.get("/api/auth/me", headers=_auth(data))
    assert me.status_code == 200
    assert me.json()["data"]["user"]["id"] == data["user"]["id"]

    bad_login = client.post(
        "/api/auth/login",
        json_data={"email": data["user"]["email"], "password": "wrong-password"},
    )
    assert bad_login.status_code == 401
    assert bad_login.json()["success"] is False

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
    assert rotated["access_token"]
    assert rotated["refresh_token"] != tokens["refresh_token"]

    logout = client.post(
        "/api/auth/logout",
        json_data={"refresh_token": rotated["refresh_token"]},
        headers={"Authorization": f"Bearer {rotated['access_token']}"},
    )
    assert logout.status_code == 200
    assert logout.json()["data"]["logged_out"] is True


def test_register_validation_422_envelope() -> None:
    response = client.post(
        "/api/auth/register",
        json_data={"name": "", "email": "not-an-email", "password": "short"},
    )
    assert response.status_code == 422
    body = response.json()
    assert body["success"] is False
    assert body["error"]["status"] == 422
    assert "email" in body["errors"]


def test_notes_crud_requires_auth_and_is_per_user() -> None:
    assert client.get("/api/notes").status_code == 401
    assert client.get("/api/profile").status_code == 401

    alice = _register()
    bob = _register()

    profile = client.get("/api/profile", headers=_auth(alice))
    assert profile.status_code == 200
    assert profile.json()["data"]["user"]["email"] == alice["user"]["email"]

    created = client.post(
        "/api/notes",
        json_data={"title": "First", "body": "Hello Spanstack"},
        headers=_auth(alice),
    )
    assert created.status_code == 201
    note = created.json()["data"]["note"]
    assert note["title"] == "First"

    invalid = client.post("/api/notes", json_data={"title": ""}, headers=_auth(alice))
    assert invalid.status_code == 422
    assert invalid.json()["errors"]["title"]

    alice_notes = client.get("/api/notes", headers=_auth(alice)).json()["data"]["notes"]
    assert [n["id"] for n in alice_notes] == [note["id"]]
    bob_notes = client.get("/api/notes", headers=_auth(bob)).json()["data"]["notes"]
    assert bob_notes == []

    # Bob cannot touch Alice's note.
    assert (
        client.put(
            f"/api/notes/{note['id']}",
            json_data={"title": "Hijack"},
            headers=_auth(bob),
        ).status_code
        == 404
    )

    updated = client.put(
        f"/api/notes/{note['id']}",
        json_data={"title": "Renamed", "body": "Updated"},
        headers=_auth(alice),
    )
    assert updated.status_code == 200
    assert updated.json()["data"]["note"]["title"] == "Renamed"

    deleted = client.delete(f"/api/notes/{note['id']}", headers=_auth(alice))
    assert deleted.status_code == 200
    assert deleted.json()["data"] == {"id": note["id"], "deleted": True}
    assert client.get("/api/notes", headers=_auth(alice)).json()["data"]["notes"] == []
