# Contract tests for the ai-chat example backend (Milestone 6).
#
# Offline only: the local deterministic provider is forced for module load
# (whatever the shell exports), sample docs are ingested at startup, and
# no network / real API keys are involved.
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

_saved_env = {
    name: os.environ.get(name)
    for name in ("SPANSTACK_AI_PROVIDER", "SPANSTACK_AI_MODEL", "SPANSTACK_AI_USAGE_DB")
}
os.environ["SPANSTACK_AI_PROVIDER"] = "local"
os.environ.pop("SPANSTACK_AI_MODEL", None)
os.environ.pop("SPANSTACK_AI_USAGE_DB", None)

from spanstack_http import TestClient  # noqa: E402

_BACKEND = Path(__file__).resolve().parents[1] / "backend" / "app.py"
_spec = importlib.util.spec_from_file_location("ai_chat_app", _BACKEND)
assert _spec is not None and _spec.loader is not None
_module = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = _module
_spec.loader.exec_module(_module)

# Restore the shell environment; the app captured its config at load time.
for _name, _value in _saved_env.items():
    if _value is None:
        os.environ.pop(_name, None)
    else:
        os.environ[_name] = _value

client = TestClient(_module.app)


def test_health_and_ui_and_sdk_serving() -> None:
    health = client.get("/api/health")
    assert health.status_code == 200
    data = health.json()["data"]
    assert data["status"] == "ok"
    assert data["provider"] == "local"
    assert data["demo"] is True
    assert "not a real model" in data["demo_note"]
    assert data["rag_chunks"] >= 3

    index = client.get("/")
    assert index.status_code == 200
    assert "Spanstack" in index.text
    assert "not a real model" in index.text  # demo banner copy

    sdk = client.get("/sdk/ai/src/index.js")
    assert sdk.status_code == 200
    assert "createAIClient" in sdk.text

    traversal = client.get("/sdk/../backend/app.py")
    assert traversal.status_code == 404


def test_chat_endpoint() -> None:
    response = client.post("/api/ai/chat", json_data={"message": "hello spanstack"})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert "hello spanstack" in data["text"]
    assert "not a real model" in data["text"]
    assert data["provider"] == "local"
    assert data["demo"] is True
    assert data["usage"]["total_tokens"] > 0

    # messages-array form (what @spanstack/ai sends for arrays)
    response = client.post(
        "/api/ai/chat",
        json_data={"messages": [{"role": "user", "content": "array hello"}]},
    )
    assert response.status_code == 200
    assert "array hello" in response.json()["data"]["text"]


def test_chat_validation() -> None:
    response = client.post("/api/ai/chat", json_data={"message": "  "})
    assert response.status_code == 422
    body = response.json()
    assert body["success"] is False
    assert body["errors"]["message"]


def test_stream_endpoint_sse_tokens() -> None:
    response = client.post("/api/ai/chat/stream", json_data={"message": "stream hello"})
    assert response.status_code == 200, response.text
    assert "text/event-stream" in response.headers.get("content-type", "")
    text = response.text
    assert "data:" in text
    assert '"delta"' in text
    assert "stream" in text and "hello" in text
    assert '"done": true' in text
    assert '"usage"' in text


def test_rag_ask_returns_citations_and_sources() -> None:
    response = client.post(
        "/api/ai/rag/ask", json_data={"question": "What is the slogan of Spanstack?"}
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert "Build Anything" in data["text"]
    assert data["citations"], "expected [n] citations in the answer"
    assert data["sources"]
    first = data["sources"][0]
    assert first["citation"] == 1
    assert first["source"].endswith(".md")
    assert "[1]" in data["text"]


def test_agent_calculator_trace() -> None:
    response = client.post("/api/ai/agent", json_data={"task": "what is 2*(3+4)?"})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["text"] == "The result is 14."
    assert data["stopped_reason"] == "final"
    assert data["seeded_tool"] == "calculator"
    tool_steps = [s for s in data["steps"] if s["kind"] == "tool"]
    assert len(tool_steps) == 1
    assert tool_steps[0]["tool_name"] == "calculator"
    assert tool_steps[0]["result"] == {"result": 14.0}


def test_agent_datetime_and_plain_task() -> None:
    response = client.post("/api/ai/agent", json_data={"task": "what time is it?"})
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["seeded_tool"] == "datetime_now"
    assert "current UTC date and time" in data["text"]

    response = client.post("/api/ai/agent", json_data={"task": "hello there"})
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["seeded_tool"] is None
    assert "not a real model" in data["text"]


def test_usage_endpoint_counts_calls() -> None:
    before = client.get("/api/ai/usage").json()["data"]
    assert before["provider"] == "local"
    assert before["demo"] is True
    assert before["total_cost_usd"] == 0  # no price table configured

    client.post("/api/ai/chat", json_data={"message": "count me"})
    after = client.get("/api/ai/usage").json()["data"]
    assert after["records"] == before["records"] + 1
    assert after["total_tokens"] > before["total_tokens"]
    assert any(row["provider"] == "local" and row["kind"] == "chat" for row in after["by_provider"])
