import importlib.util
from pathlib import Path

from spanstack_http import TestClient

_spec = importlib.util.spec_from_file_location(
    "advanced3_example_app", Path(__file__).parent / "main.py"
)
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
app = _module.app


def test_analytics_and_signup_flow():
    client = TestClient(app)
    assert client.get("/").status_code == 200
    r = client.post(
        "/signup",
        data={"name": "Salahuddin", "email": "s@example.com", "plan": "pro"},
    )
    assert r.status_code == 200 and r.json()["ok"] is True
    stats = client.get("/stats").json()
    assert stats["pageviews"] >= 1
    assert stats["total_events"] >= 2


def test_signup_validation_and_admin():
    client = TestClient(app)
    r = client.post("/signup", data={"name": "", "email": "bad", "plan": "pro"})
    assert r.status_code == 422
    r = client.get("/admin")
    assert r.status_code == 200 and "posts" in r.text.lower()
    r = client.get("/admin/posts")
    assert r.status_code == 200 and "Hello Spanstack" in r.text
