import importlib.util
from pathlib import Path

from spanstack_http import TestClient

_spec = importlib.util.spec_from_file_location(
    "advanced_example_app", Path(__file__).parent / "main.py"
)
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
app, application = _module.app, _module.application


def test_graphql_query_and_mutation():
    client = TestClient(app)
    r = client.post("/graphql", json_data={"query": '{ hello(name: "Salahuddin") }'})
    assert r.status_code == 200 and r.json()["data"]["hello"] == "Hello, Salahuddin!"
    r = client.post("/graphql", json_data={"query": 'mutation { addNote(text: "hi") }'})
    assert "saved" in r.json()["data"]["addNote"]


def test_search_and_i18n_and_health():
    client = TestClient(app)
    assert client.get("/search?q=spanstack").json()["total"] >= 1
    r = client.get("/greet", headers={"Accept-Language": "fa"})
    assert r.json()["locale"] == "fa"
    assert TestClient(application).get("/health/live").status_code == 200


def test_idempotency_replay():
    client = TestClient(app)
    headers = {"Idempotency-Key": "advanced-example-key-1"}
    first = client.post("/notes", json_data={"text": "once"}, headers=headers)
    second = client.post("/notes", json_data={"text": "once"}, headers=headers)
    assert first.json()["count"] == second.json()["count"]
    assert second.headers.get("idempotency-replayed") == "true"
