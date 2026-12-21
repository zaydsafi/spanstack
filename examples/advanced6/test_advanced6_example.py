import importlib.util
from pathlib import Path

from spanstack_http import TestClient

_spec = importlib.util.spec_from_file_location(
    "advanced6_example_app", Path(__file__).parent / "main.py"
)
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
app = _module.app


def test_invoice_and_pay():
    client = TestClient(app)
    assert client.get("/").status_code == 200
    data = client.get("/invoice").json()
    assert data["total"] == "108.00"
    assert data["balance_due"] == "58.00"
    r = client.post("/pay")
    assert r.status_code == 200 and r.json()["status"] == "paid"
    assert client.get("/invoice").json()["balance_due"] == "0.00"


def test_event_and_check_in():
    client = TestClient(app)
    data = client.get("/event").json()
    assert data["sold"] == 2
    assert data["revenue"] == {"USD": "50.00"}
    r = client.post("/check-in")
    assert r.status_code == 200 and r.json()["checked_in"] >= 1
