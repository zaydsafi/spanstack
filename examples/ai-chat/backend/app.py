# Spanstack ai-chat example backend (Milestone 6).
#
# Chat / streaming / RAG / agent / usage endpoints over spanstack-ai, plus a
# brand-styled chat UI that imports the real @spanstack/ai JS SDK from /sdk
# (zero install, like examples/fullstack-vanilla).
#
# Run from the repository root:
#   uv run spanstack dev --app examples/ai-chat/backend/app.py:app
# then open http://127.0.0.1:8000/
#
# Provider configuration (environment only; keys are NEVER committed or
# returned by any endpoint):
#   SPANSTACK_AI_PROVIDER   default "local" — a deterministic offline
#                        stand-in, NOT a real model (demo mode)
#   SPANSTACK_AI_MODEL      optional model override
#   OPENAI_API_KEY / ANTHROPIC_API_KEY / GEMINI_API_KEY / MISTRAL_API_KEY /
#   GROQ_API_KEY / COHERE_API_KEY / HF_TOKEN
#                        key for the configured real provider, if any
#   SPANSTACK_AI_USAGE_DB   optional SQLite file persisting the usage ledger
#   SPANSTACK_ENV           default "development" for this example
#
# Live provider APIs are NOT verified in Milestone 6 (adapters are
# mock-tested); with a real provider configured this example will call it.
from __future__ import annotations

import json
import mimetypes
import os
import re
import sqlite3
from pathlib import Path
from typing import Any

from spanstack_ai import (
    PROVIDER_KEY_ENV,
    Agent,
    AIClient,
    AIError,
    ChatRequest,
    ChatResponse,
    InMemoryVectorStore,
    LocalProvider,
    Message,
    ProviderConfig,
    RagPipeline,
    Usage,
    UsageLedger,
    create_provider,
    default_tool_registry,
    estimate_tokens,
    list_providers,
    load_directory,
    safe_calculate,
    scripted_tool_call,
)
from spanstack_core import Application
from spanstack_http import CORSMiddleware, JSONResponse, Request, Response, SSEResponse
from spanstack_mvc import ViewEngine

BASE_DIR = Path(__file__).resolve().parent
EXAMPLE_DIR = BASE_DIR.parent
FRONTEND_DIR = EXAMPLE_DIR / "frontend"
SAMPLE_DOCS_DIR = EXAMPLE_DIR / "sample-docs"
REPO_ROOT = EXAMPLE_DIR.parents[1]
JS_SDK_DIR = REPO_ROOT / "packages" / "spanstack-frontend" / "js"
RAG_NAMESPACE = "spanstack-docs"
MAX_TEXT_LENGTH = 4000

app = Application("ai-chat", env=os.environ.get("SPANSTACK_ENV", "development"))
app.add_middleware(CORSMiddleware, allow_origins=["*"])


def success(data: Any, status: int = 200) -> JSONResponse:
    return JSONResponse({"success": True, "data": data}, status_code=status)


def failure(status: int, message: str, errors: dict[str, list[str]] | None = None) -> JSONResponse:
    body: dict[str, Any] = {"success": False, "error": {"status": status, "message": message}}
    if errors is not None:
        body["errors"] = errors
    return JSONResponse(body, status_code=status)


# ---------------------------------------------------------------------------
# AI wiring: one shared client + ledger for chat/stream/RAG; the agent gets
# a per-request client sharing the same ledger (the local demo provider is
# seeded per task). A missing key / unknown provider does not crash the
# app: the UI still loads and AI endpoints return a clear 503.
# ---------------------------------------------------------------------------
_config = ProviderConfig.from_env()
_config.provider = _config.provider.lower()
_usage_db = os.environ.get("SPANSTACK_AI_USAGE_DB")
if _usage_db:
    Path(_usage_db).parent.mkdir(parents=True, exist_ok=True)
_ledger = UsageLedger(_usage_db) if _usage_db else UsageLedger()

_config_error: str | None = None
_client: AIClient | None = None
if _config.provider not in list_providers():
    _config_error = (
        f"unknown AI provider {_config.provider!r}; known providers: {', '.join(list_providers())}"
    )
elif PROVIDER_KEY_ENV.get(_config.provider) and not _config.resolve_api_key():
    names = " or ".join(PROVIDER_KEY_ENV[_config.provider])
    _config_error = (
        f"no API key for provider {_config.provider!r}: set {names} in the "
        "server environment, or use SPANSTACK_AI_PROVIDER=local for the offline demo"
    )
else:
    _client = AIClient(
        create_provider(_config),
        ledger=_ledger,
        default_model=_config.model,
        timeout=_config.timeout,
    )

IS_DEMO = _config.provider == "local"
PROVIDER_NAME = _config.provider
MODEL_NAME = (
    _client.provider.default_model if _client is not None else (_config.model or "unconfigured")
)

# RAG: bundled sample docs (incl. Spanstack excerpts) ingested at startup into
# an in-memory store. Providers without embeddings get a clear 501 on ask.
_store = InMemoryVectorStore()
_rag: RagPipeline | None = None
_rag_chunks = 0
_rag_error: str | None = None
if _client is not None:
    if _client.provider.capabilities.embeddings:
        _rag = RagPipeline(_client, _store, namespace=RAG_NAMESPACE, top_k=3)
        try:
            _rag_chunks = _rag.ingest_documents(load_directory(SAMPLE_DOCS_DIR))
        except Exception as exc:  # noqa: BLE001 - example startup boundary
            _rag_error = f"sample-doc ingest failed: {exc}"
            _rag = None
    else:
        _rag_error = (
            f"provider {_config.provider!r} does not support embeddings, "
            "so RAG is unavailable with this configuration"
        )


def _unavailable() -> JSONResponse | None:
    if _client is None:
        return failure(503, _config_error or "AI provider is not configured")
    return None


def _usage_dict(usage: Usage) -> dict[str, int]:
    return {
        "prompt_tokens": usage.prompt_tokens,
        "completion_tokens": usage.completion_tokens,
        "embedding_tokens": usage.embedding_tokens,
        "total_tokens": usage.total_tokens,
    }


async def _json_body(request: Request) -> dict[str, Any]:
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001 - malformed JSON is a 422 below
        data = {}
    return data if isinstance(data, dict) else {}


def _validate_text(data: dict[str, Any], field: str) -> tuple[str, JSONResponse | None]:
    value = str(data.get(field) or "").strip()
    if not value:
        return "", failure(422, "Validation failed", {field: [f"{field} is required"]})
    if len(value) > MAX_TEXT_LENGTH:
        return "", failure(
            422,
            "Validation failed",
            {field: [f"{field} must be at most {MAX_TEXT_LENGTH} characters"]},
        )
    return value, None


def _messages_from(data: dict[str, Any]) -> tuple[list[Message], JSONResponse | None]:
    raw = data.get("messages")
    if isinstance(raw, list) and raw:
        messages: list[Message] = []
        for item in raw:
            if not isinstance(item, dict):
                return [], failure(
                    422, "Validation failed", {"messages": ["each message must be an object"]}
                )
            role = str(item.get("role") or "user")
            content = str(item.get("content") or "")
            if role not in ("system", "user", "assistant", "tool") or not content.strip():
                return [], failure(
                    422,
                    "Validation failed",
                    {"messages": ["each message needs a valid role and non-empty content"]},
                )
            messages.append(Message(role=role, content=content[:MAX_TEXT_LENGTH]))
        return messages, None
    message, error = _validate_text(data, "message")
    if error is not None:
        return [], error
    messages = []
    system = str(data.get("system") or "").strip()
    if system:
        messages.append(Message.system(system[:MAX_TEXT_LENGTH]))
    messages.append(Message.user(message))
    return messages, None


# --- local demo agent seeding (same documented behaviour as the CLI) -------
# The deterministic local provider cannot choose tools itself, so simple
# calculator / datetime / text-stats intents seed one scripted tool call
# and the final answer is composed from the tool result. Demo behaviour,
# not model reasoning. Real providers run the agent loop unscripted.
_WORD_OPERATORS = (
    (r"\bdivided by\b", "/"),
    (r"\bmultiplied by\b", "*"),
    (r"\btimes\b", "*"),
    (r"\bplus\b", "+"),
    (r"\bminus\b", "-"),
)
_PERCENT_OF = re.compile(r"(\d+(?:\.\d+)?)\s*%\s+of\s+(\d+(?:\.\d+)?)")
_EXPRESSION = re.compile(r"\(?\s*-?\d[\d\s.+\-*/%()]*\d\s*\)?")
_DATETIME_INTENT = re.compile(
    r"\b(what(?:'s| is)?\s+(?:the\s+)?(?:time|date|day)|current\s+(?:time|date)|"
    r"time\s+now|date\s+today|today'?s\s+date)\b",
    re.IGNORECASE,
)
_TEXT_STATS_INTENT = re.compile(
    r"\bcount\s+(?:the\s+)?(?:words|characters|sentences)\s+in[:\s]+(.+)",
    re.IGNORECASE | re.DOTALL,
)


def _seed_tool_call(task: str) -> tuple[str, dict[str, Any]] | None:
    percent = _PERCENT_OF.search(task)
    if percent:
        return "calculator", {"expression": f"{percent.group(1)} / 100 * {percent.group(2)}"}
    lowered = task.lower()
    for pattern, symbol in _WORD_OPERATORS:
        lowered = re.sub(pattern, f" {symbol} ", lowered)
    for match in _EXPRESSION.finditer(lowered):
        expression = match.group(0).strip()
        while expression.startswith("(") and expression.count("(") > expression.count(")"):
            expression = expression[1:].strip()
        while expression.endswith(")") and expression.count(")") > expression.count("("):
            expression = expression[:-1].strip()
        if not re.search(r"\d\s*[-+*/%]\s*\(?\s*-?\d", expression):
            continue
        try:
            safe_calculate(expression)
        except Exception:  # noqa: BLE001 - not a usable expression
            continue
        return "calculator", {"expression": " ".join(expression.split())}
    if _DATETIME_INTENT.search(task):
        return "datetime_now", {}
    stats = _TEXT_STATS_INTENT.search(task)
    if stats:
        return "text_stats", {"text": stats.group(1).strip().strip("\"'")}
    return None


class DemoLocalProvider(LocalProvider):
    """Local provider + scripted tool seeding for the agent demo."""

    def __init__(self, task: str, *, model: str | None = None) -> None:
        seed = _seed_tool_call(task)
        script = [[scripted_tool_call(seed[0], seed[1])]] if seed else None
        super().__init__(model=model, script=script)
        self.seeded_tool = seed[0] if seed else None

    def chat(self, request: ChatRequest) -> ChatResponse:
        messages = request.messages
        if messages and messages[-1].role == "tool":
            text = _format_tool_observation(messages[-1].name, messages[-1].text)
            return ChatResponse(
                text=text,
                usage=Usage(
                    prompt_tokens=estimate_tokens(messages[-1].text),
                    completion_tokens=estimate_tokens(text),
                ),
                model=request.model or self.default_model,
                provider=self.name,
                finish_reason="stop",
            )
        return super().chat(request)


def _format_tool_observation(name: str | None, observation: str) -> str:
    try:
        data = json.loads(observation)
    except ValueError:
        data = None
    if name == "calculator" and isinstance(data, dict) and "result" in data:
        result = data["result"]
        shown = int(result) if float(result).is_integer() else result
        return f"The result is {shown}."
    if name == "datetime_now" and isinstance(data, dict):
        return f"The current UTC date and time is {data.get('iso', observation)}."
    if name == "text_stats" and isinstance(data, dict):
        return (
            f"That text has {data.get('words')} word(s), "
            f"{data.get('characters')} character(s) and "
            f"{data.get('sentences')} sentence(s)."
        )
    return f"Tool result: {observation}"


# --- endpoints ---------------------------------------------------------------
@app.get("/api/health")
async def health() -> JSONResponse:
    return success(
        {
            "status": "ok",
            "provider": PROVIDER_NAME,
            "model": MODEL_NAME,
            "demo": IS_DEMO,
            "demo_note": ("local deterministic provider — not a real model" if IS_DEMO else None),
            "configured": _client is not None,
            "config_error": _config_error,
            "rag_namespace": RAG_NAMESPACE,
            "rag_chunks": _store.count(RAG_NAMESPACE),
            "rag_error": _rag_error,
        }
    )


@app.post("/api/ai/chat")
async def ai_chat(request: Request) -> JSONResponse:
    unavailable = _unavailable()
    if unavailable is not None:
        return unavailable
    assert _client is not None
    data = await _json_body(request)
    messages, error = _messages_from(data)
    if error is not None:
        return error
    try:
        response = _client.chat(messages, model=data.get("model") or None)
    except AIError as exc:
        return failure(exc.status or 502, exc.message)
    return success(
        {
            "text": response.text,
            "provider": response.provider,
            "model": response.model,
            "demo": IS_DEMO,
            "usage": _usage_dict(response.usage),
        }
    )


@app.post("/api/ai/chat/stream")
async def ai_chat_stream(request: Request) -> Any:
    unavailable = _unavailable()
    if unavailable is not None:
        return unavailable
    assert _client is not None
    data = await _json_body(request)
    messages, error = _messages_from(data)
    if error is not None:
        return error
    client = _client
    model = data.get("model") or None

    def events() -> Any:
        usage: Usage | None = None
        try:
            for chunk in client.stream(messages, model=model):
                if chunk.usage is not None:
                    usage = chunk.usage
                if chunk.delta:
                    yield {
                        "data": {
                            "delta": chunk.delta,
                            "provider": chunk.provider,
                            "model": chunk.model,
                        }
                    }
        except AIError as exc:
            yield {"event": "error", "data": {"error": exc.message, "done": True}}
            return
        yield {
            "data": {
                "done": True,
                "provider": PROVIDER_NAME,
                "model": MODEL_NAME,
                "demo": IS_DEMO,
                "usage": _usage_dict(usage or Usage()),
            }
        }

    return SSEResponse(events())


@app.post("/api/ai/rag/ask")
async def ai_rag_ask(request: Request) -> JSONResponse:
    unavailable = _unavailable()
    if unavailable is not None:
        return unavailable
    if _rag is None:
        return failure(501, _rag_error or "RAG is unavailable with this configuration")
    data = await _json_body(request)
    question, error = _validate_text(data, "question")
    if error is not None:
        return error
    namespace = str(data.get("namespace") or RAG_NAMESPACE)
    try:
        top_k = int(data.get("top_k") or 3)
    except (TypeError, ValueError):
        return failure(422, "Validation failed", {"top_k": ["top_k must be an integer"]})
    top_k = max(1, min(top_k, 10))
    try:
        answer = _rag.answer(question, namespace=namespace, top_k=top_k)
    except AIError as exc:
        return failure(exc.status or 502, exc.message)
    return success(
        {
            "text": answer.text,
            "citations": answer.citations,
            "namespace": namespace,
            "demo": IS_DEMO,
            "sources": [
                {
                    "citation": chunk.citation,
                    # Basename only: do not leak server filesystem paths.
                    "source": Path(str(chunk.metadata.get("source", "unknown"))).name,
                    "score": round(chunk.score, 4),
                    "text": chunk.text,
                }
                for chunk in answer.sources
            ],
        }
    )


@app.post("/api/ai/agent")
async def ai_agent(request: Request) -> JSONResponse:
    unavailable = _unavailable()
    if unavailable is not None:
        return unavailable
    assert _client is not None
    data = await _json_body(request)
    task, error = _validate_text(data, "task")
    if error is not None:
        return error
    try:
        max_steps = int(data.get("max_steps") or 8)
    except (TypeError, ValueError):
        return failure(422, "Validation failed", {"max_steps": ["max_steps must be an integer"]})
    max_steps = max(1, min(max_steps, 16))

    seeded_tool: str | None = None
    if IS_DEMO:
        provider = DemoLocalProvider(task, model=_config.model)
        seeded_tool = provider.seeded_tool
        client = AIClient(provider, ledger=_ledger, default_model=_config.model)
    else:
        client = _client
    agent = Agent(client, default_tool_registry(), max_steps=max_steps)
    try:
        result = agent.run(task)
    except AIError as exc:
        return failure(exc.status or 502, exc.message)
    return success(
        {
            "text": result.text,
            "stopped_reason": result.stopped_reason,
            "demo": IS_DEMO,
            "seeded_tool": seeded_tool,
            "usage": _usage_dict(result.usage),
            "steps": [
                {
                    "kind": step.kind,
                    "tool_name": step.tool_name,
                    "arguments": step.arguments,
                    "result": step.result,
                    "error": step.error,
                    "latency_ms": round(step.latency_ms, 3),
                }
                for step in result.steps
            ],
        }
    )


@app.get("/api/ai/usage")
async def ai_usage() -> JSONResponse:
    # Persisted ledger (if configured) is the source of truth across
    # restarts; otherwise report this process's in-memory ledger.
    if _usage_db and Path(_usage_db).exists():
        conn = sqlite3.connect(str(_usage_db))
        try:
            total = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(prompt_tokens),0), "
                "COALESCE(SUM(completion_tokens),0), "
                "COALESCE(SUM(embedding_tokens),0), COALESCE(SUM(cost_usd),0) "
                "FROM ai_usage"
            ).fetchone()
            today = conn.execute(
                "SELECT COALESCE(SUM(cost_usd),0) FROM ai_usage WHERE day = date('now')"
            ).fetchone()
            rows = conn.execute(
                "SELECT provider, model, kind, COUNT(*), "
                "COALESCE(SUM(prompt_tokens+completion_tokens+embedding_tokens),0), "
                "COALESCE(SUM(cost_usd),0) FROM ai_usage "
                "GROUP BY provider, model, kind ORDER BY provider, model, kind"
            ).fetchall()
        finally:
            conn.close()
        records, prompt, completion, embedding, cost = total
        cost_today = today[0]
        by_provider = [
            {
                "provider": row[0],
                "model": row[1],
                "kind": row[2],
                "calls": row[3],
                "tokens": row[4],
                "cost_usd": row[5],
            }
            for row in rows
        ]
        persisted = True
    else:
        records = len(_ledger.records)
        usage = _ledger.total_usage()
        prompt, completion, embedding = (
            usage.prompt_tokens,
            usage.completion_tokens,
            usage.embedding_tokens,
        )
        cost = _ledger.total_cost()
        cost_today = _ledger.cost_today()
        grouped: dict[tuple[str, str, str], dict[str, Any]] = {}
        for record in _ledger.records:
            key = (record.provider, record.model, record.kind)
            entry = grouped.setdefault(
                key,
                {
                    "provider": record.provider,
                    "model": record.model,
                    "kind": record.kind,
                    "calls": 0,
                    "tokens": 0,
                    "cost_usd": 0.0,
                },
            )
            entry["calls"] += 1
            entry["tokens"] += record.usage.total_tokens
            entry["cost_usd"] += record.cost_usd
        by_provider = [grouped[key] for key in sorted(grouped)]
        persisted = False
    return success(
        {
            "provider": PROVIDER_NAME,
            "model": MODEL_NAME,
            "demo": IS_DEMO,
            "persisted": persisted,
            "records": records,
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "embedding_tokens": embedding,
            "total_tokens": prompt + completion + embedding,
            "total_cost_usd": cost,
            "cost_today_usd": cost_today,
            "by_provider": by_provider,
            "note": (
                "Costs are zero unless a price table is configured in code "
                "(AIClient price_table); token counts are provider-reported "
                "or estimated."
            ),
        }
    )


# --- frontend + SDK serving (same pattern as fullstack-vanilla) -------------
def _serve_file(root: Path, url_path: str) -> Response:
    root = root.resolve()
    candidate = (root / url_path.lstrip("/")).resolve()
    if candidate != root and root not in candidate.parents:
        return failure(404, "Not Found")
    if candidate.is_dir():
        candidate = candidate / "index.html"
    if not candidate.is_file():
        return failure(404, "Not Found")
    media_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
    if candidate.suffix == ".js":
        media_type = "text/javascript; charset=utf-8"
    return Response(
        candidate.read_bytes(),
        headers={"content-type": media_type, "cache-control": "no-cache"},
    )


@app.get("/sdk/{path:path}")
async def serve_sdk(path: str) -> Response:
    return _serve_file(JS_SDK_DIR, path)


# The app shell is a .spans view (frontend/index.spans), rendered by
# the ViewEngine; main.js/styles.css stay static files.  (This replaces
# spanstack_frontend.mount_frontend, which serves a static index.html;
# the SPA-fallback semantics below are the same.)
views = ViewEngine(FRONTEND_DIR)
app.set_views(views)


def _render_index(request: Request) -> Response:
    return views.render_response(
        "index",
        {"title": "Spanstack — AI Chat Example"},
        request=request,
        headers={"cache-control": "no-cache"},
    )


@app.get("/")
async def _index(request: Request) -> Response:
    return _render_index(request)


@app.get("/{path:path}")
async def _spa_fallback(request: Request, path: str) -> Response:
    if path.startswith("api/") or path.endswith(".spans"):
        # API misses stay JSON 404s; view source is never served raw.
        return failure(404, "Not Found")
    response = _serve_file(FRONTEND_DIR, path)
    if response.status_code == 404 and "." not in Path(path).name:
        return _render_index(request)
    return response
