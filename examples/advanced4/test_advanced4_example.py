import importlib.util
from pathlib import Path

from spanstack_http import TestClient

_spec = importlib.util.spec_from_file_location(
    "advanced4_example_app", Path(__file__).parent / "main.py"
)
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
app = _module.app


def test_checkout_totals_exact():
    client = TestClient(app)
    assert client.get("/").status_code == 200
    r = client.post("/checkout")
    assert r.status_code == 200
    body = r.json()
    # 2 x 19.99 = 39.98; SAVE10 -> 4.00; shipping 5.00; tax 10% of 35.98 = 3.60
    assert body["subtotal"] == "39.98"
    assert body["discount"] == "4.00"
    assert body["total"] == "44.58"
    assert body["status"] in ("paid", "OrderStatus.PAID")


def test_booking_slots_and_book():
    client = TestClient(app)
    slots = client.get("/slots").json()["slots"]
    assert slots, "expected Monday slots"
    r = client.post("/book")
    assert r.status_code == 200 and r.json()["ok"] is True
    after = client.get("/slots").json()["slots"]
    assert len(after) < len(slots)  # booked slot (+buffer) removed
