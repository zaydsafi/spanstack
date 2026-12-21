# CLI tests for `spanstack ai ...` (Milestone 6). Offline only: the local
# deterministic provider, tmp SQLite files, and clearly-fake env keys.
# No network calls to AI providers are made here.
from __future__ import annotations

import pytest
from spanstack_cli import __version__
from spanstack_cli.ai import seed_local_tool_call
from spanstack_cli.main import main

FAKE_KEY = "fake-test-key-do-not-print-1234"
KEY_ENVS = (
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "MISTRAL_API_KEY",
    "GROQ_API_KEY",
    "COHERE_API_KEY",
    "HF_TOKEN",
    "HUGGINGFACE_API_KEY",
    "SPANSTACK_AI_PROVIDER",
    "SPANSTACK_AI_MODEL",
    "SPANSTACK_AI_BASE_URL",
    "SPANSTACK_AI_API_KEY_ENV",
    "SPANSTACK_AI_USAGE_DB",
)


@pytest.fixture(autouse=True)
def clean_ai_env(monkeypatch):
    for name in KEY_ENVS:
        monkeypatch.delenv(name, raising=False)


def test_ai_help_lists_subcommands(capsys):
    assert main(["ai"]) == 0
    out = capsys.readouterr().out
    for word in ("providers", "models", "chat", "embed", "rag", "agent", "usage"):
        assert word in out


def test_ai_providers_lists_capabilities_and_key_presence(capsys, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", FAKE_KEY)
    assert main(["ai", "providers"]) == 0
    out = capsys.readouterr().out
    assert "openai" in out and "anthropic" in out and "local" in out
    assert "capabilities:" in out and "embeddings" in out
    assert "present (OPENAI_API_KEY, value hidden)" in out
    assert "MISSING (set ANTHROPIC_API_KEY)" in out
    assert "not a real model" in out
    assert FAKE_KEY not in out


def test_ai_models_offline_default(capsys):
    assert main(["ai", "models"]) == 0
    out = capsys.readouterr().out
    assert "provider: local" in out
    assert "local-extractive-1" in out
    assert "offline" in out


def test_ai_models_unknown_provider(capsys):
    assert main(["ai", "models", "--provider", "nope"]) == 2
    assert "unknown AI provider" in capsys.readouterr().err


def test_ai_chat_local_and_stream(capsys):
    assert main(["ai", "chat", "hello spanstack"]) == 0
    out = capsys.readouterr().out
    assert "not a real model" in out and "hello spanstack" in out

    assert main(["ai", "chat", "--provider", "local", "--stream", "stream please"]) == 0
    out = capsys.readouterr().out
    assert "stream please" in out

    assert main(["ai", "chat", "--system", "be brief", "hi"]) == 0
    assert "hi" in capsys.readouterr().out


def test_ai_chat_missing_key_is_clear_error(capsys):
    assert main(["ai", "chat", "--provider", "openai", "hi"]) == 2
    err = capsys.readouterr().err
    assert "no API key for provider 'openai'" in err
    assert "OPENAI_API_KEY" in err


def test_ai_embed_reports_dimensions(capsys):
    assert main(["ai", "embed", "hello world"]) == 0
    out = capsys.readouterr().out
    assert "dimensions: 256" in out
    assert "first values:" in out


def test_ai_rag_ingest_and_ask_with_citations(tmp_path, capsys):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "spanstack.txt").write_text(
        "Spanstack is a universal full-stack framework. "
        "The slogan of Spanstack is Build Anything Connect Everything. "
        "Milestone 6 adds the AI ecosystem with providers and RAG.\n",
        encoding="utf-8",
    )
    (docs / "france.txt").write_text(
        "The capital of France is Paris. Paris is known for the Eiffel Tower.\n",
        encoding="utf-8",
    )
    db = tmp_path / "vectors.sqlite3"

    # Ask before ingest: clear error, no empty db created by the ask itself.
    assert main(["ai", "rag", "ask", "What is Spanstack?", "--db", str(db)]) == 1
    assert "ingest" in capsys.readouterr().err
    assert not db.exists()

    assert main(["ai", "rag", "ingest", str(docs), "--db", str(db)]) == 0
    out = capsys.readouterr().out
    assert "Ingested 2 document(s)" in out and "chunk(s) stored" in out

    assert main(["ai", "rag", "ask", "What is the slogan of Spanstack?", "--db", str(db)]) == 0
    out = capsys.readouterr().out
    assert "Build Anything" in out
    assert "[1]" in out and "Sources:" in out and "spanstack.txt" in out
    assert "Citations used:" in out


def test_ai_rag_default_db_path(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    doc = tmp_path / "note.txt"
    doc.write_text("Spanstack connects everything in one ecosystem.\n", encoding="utf-8")
    assert main(["ai", "rag", "ingest", str(doc)]) == 0
    capsys.readouterr()
    assert (tmp_path / ".spanstack" / "ai-vectors.sqlite3").exists()
    assert main(["ai", "rag", "ask", "What does Spanstack connect?"]) == 0
    assert "Sources:" in capsys.readouterr().out


def test_ai_agent_calculator_datetime_and_plain(capsys):
    assert main(["ai", "agent", "run", "what is 2*(3+4)?"]) == 0
    captured = capsys.readouterr()
    assert "tool calculator" in captured.out
    assert "The result is 14." in captured.out
    assert "scripted" in captured.err  # demo seeding is disclosed

    assert main(["ai", "agent", "run", "what time is it?"]) == 0
    out = capsys.readouterr().out
    assert "tool datetime_now" in out
    assert "current UTC date and time" in out

    assert main(["ai", "agent", "run", "hello there"]) == 0
    captured = capsys.readouterr()
    assert "not a real model" in captured.out
    assert "no simple tool intent" in captured.err


def test_seed_local_tool_call_intents():
    assert seed_local_tool_call("calculate 15% of 200") == (
        "calculator",
        {"expression": "15 / 100 * 200"},
    )
    assert seed_local_tool_call("what is 6 times 7?") == (
        "calculator",
        {"expression": "6 * 7"},
    )
    assert seed_local_tool_call("what is today's date?") == ("datetime_now", {})
    name, args = seed_local_tool_call("count the words in: one two three")  # type: ignore[misc]
    assert name == "text_stats" and args["text"] == "one two three"
    assert seed_local_tool_call("tell me a story") is None
    # A bare year / date is not a calculator intent.
    assert seed_local_tool_call("what happened in 2026?") is None


def test_ai_usage_session_note_and_persisted_ledger(tmp_path, monkeypatch, capsys):
    assert main(["ai", "usage"]) == 0
    out = capsys.readouterr().out
    assert "No persisted usage ledger configured" in out
    assert "SPANSTACK_AI_USAGE_DB" in out

    usage_db = tmp_path / "usage.sqlite3"
    monkeypatch.setenv("SPANSTACK_AI_USAGE_DB", str(usage_db))
    assert main(["ai", "chat", "ledger test"]) == 0
    capsys.readouterr()
    assert main(["ai", "usage"]) == 0
    out = capsys.readouterr().out
    assert "records:" in out and "1" in out
    assert "local/local-extractive-1 chat" in out
    assert "total cost (USD)" in out


def test_doctor_reports_ai_without_printing_key(capsys, monkeypatch):
    monkeypatch.setenv("SPANSTACK_AI_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", FAKE_KEY)
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "spanstack_ai" in out and __version__ in out
    assert "packages      71" in out
    assert "ai provider   openai" in out
    assert "present (OPENAI_API_KEY, value hidden)" in out
    assert FAKE_KEY not in out
