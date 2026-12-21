import importlib.util
from pathlib import Path

from spanstack_http import TestClient

_spec = importlib.util.spec_from_file_location(
    "advanced5_example_app", Path(__file__).parent / "main.py"
)
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
app = _module.app


def test_pipeline_and_advance():
    client = TestClient(app)
    assert client.get("/").status_code == 200
    pipeline = client.get("/pipeline").json()
    assert pipeline["lead"] == {"EUR": "12000"}
    assert pipeline["qualified"] == {"EUR": "3000"}
    r = client.post("/advance")
    assert r.status_code == 200 and r.json()["stage"] == "qualified"
    assert client.get("/pipeline").json()["qualified"] == {"EUR": "15000"}


def test_board_and_move():
    client = TestClient(app)
    board = client.get("/board").json()
    assert board["active_cards"] == 3
    assert board["lists"][0] == {"name": "To do", "cards": ["Kickoff call", "Draft proposal"]}
    r = client.post("/move")
    assert r.status_code == 200 and r.json()["list"] == "Doing"
    after = client.get("/board").json()
    assert after["lists"][1]["cards"] == ["Kickoff call"]
