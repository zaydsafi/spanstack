import importlib.util
from pathlib import Path

from spanstack_http import TestClient

_spec = importlib.util.spec_from_file_location(
    "advanced2_example_app", Path(__file__).parent / "main.py"
)
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
app = _module.app


def test_ui_showcase():
    r = TestClient(app).get("/ui")
    assert r.status_code == 200 and "Spanstack" in r.text


def test_notify_and_inbox():
    client = TestClient(app)
    r = client.post("/notify", json_data={"user_id": "7", "message": "salam"})
    assert r.status_code == 200 and "database" in r.json()["delivered"]
    r = client.get("/inbox/7")
    assert r.json()["unread"] >= 1
    assert any(i["data"].get("message") == "salam" for i in r.json()["items"])
