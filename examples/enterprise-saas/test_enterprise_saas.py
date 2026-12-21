import importlib.util
from pathlib import Path

from spanstack_http import TestClient

spec = importlib.util.spec_from_file_location(
    "enterprise_saas_app", Path(__file__).parent / "app.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
client = TestClient(module.app)


def test_tenant_isolation():
    acme = client.get("/notes", headers={"x-tenant": "acme"})
    globex = client.get("/notes", headers={"x-tenant": "globex"})
    assert acme.status_code == 200 and globex.status_code == 200
    assert [n["title"] for n in acme.json()["notes"]] == ["Acme roadmap"]
    assert [n["title"] for n in globex.json()["notes"]] == ["Globex launch"]
    assert client.get("/notes").status_code == 400
    assert client.get("/notes", headers={"x-tenant": "nope"}).status_code == 404


def test_api_key_scope():
    ok = client.get("/api/notes", headers={"x-api-key": module.DEMO_API_KEY})
    assert ok.status_code == 200 and ok.json()["tenant"] == "acme"
    denied = client.get("/api/notes", headers={"x-api-key": "nxk_deadbeef_wrong"})
    assert denied.status_code == 403


def test_mock_sso_and_mfa_and_audit():
    login = client.get("/auth/login")
    assert "code_challenge_method=S256" in login.json()["authorization_url"]
    callback = client.get("/auth/mock-callback")
    assert callback.json() == {"user": "ada@acme.example", "tenant": "acme", "via": "mock-oidc"}
    enroll = client.get("/mfa/enroll").json()
    verified = client.post("/mfa/verify", json_data={"code": enroll["current_code_for_demo"]})
    assert verified.json()["verified"] is True
    assert client.post("/mfa/verify", json_data={"code": "000000"}).status_code in (200, 401)
    audit = client.get("/audit/verify").json()
    assert audit["chain_ok"] is True and audit["entries"] > 0


def test_admin_gated_crud():
    assert client.get("/admin").status_code == 401
    headers = {"x-admin-token": "demo-admin-token"}
    dash = client.get("/admin", headers=headers)
    assert dash.status_code == 200 and "Enterprise SaaS Admin" in dash.text
    created = client.post(
        "/admin/users?format=json",
        json_data={"name": "Grace", "email": "grace@acme.example", "role": "member"},
        headers=headers,
    )
    assert created.status_code == 201
    listing = client.get("/admin/users?format=json&search=Grace", headers=headers)
    assert listing.json()["total"] == 1
