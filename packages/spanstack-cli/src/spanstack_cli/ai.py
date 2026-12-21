# AI commands for `spanstack ai ...` (Milestone 6).
#
#   spanstack ai providers                 list providers, capabilities, key presence
#   spanstack ai models [--provider NAME]  default/configured model (no network;
#                                       --live queries the provider API)
#   spanstack ai chat "msg" [--provider] [--model] [--system] [--stream]
#   spanstack ai embed "text" [--provider] [--model]
#   spanstack ai rag ingest <path> [--db FILE] [--namespace NAME]
#   spanstack ai rag ask "question" [--db FILE] [--namespace NAME]
#   spanstack ai agent run "task" [--provider] [--model] [--max-steps]
#   spanstack ai usage [--db FILE]
#
# Configuration comes from the environment (see spanstack_ai.config):
# SPANSTACK_AI_PROVIDER (default "local" — a deterministic offline stand-in,
# NOT a real model), SPANSTACK_AI_MODEL, SPANSTACK_AI_BASE_URL,
# SPANSTACK_AI_API_KEY_ENV, SPANSTACK_AI_TIMEOUT, plus the per-provider key
# variables (OPENAI_API_KEY, ANTHROPIC_API_KEY, ...). Key VALUES are never
# printed: only whether a key is present, and the env var name.
#
# RAG vectors default to .spanstack/ai-vectors.sqlite3 in the current
# directory (--db overrides). Usage is only persisted across CLI runs when
# SPANSTACK_AI_USAGE_DB (or --usage-db / `usage --db`) names a SQLite file;
# otherwise each invocation has its own in-memory ledger.
#
# `agent run` with the local provider: the local provider cannot decide to
# call tools by itself, so for simple calculator / datetime / text-stats
# intents the CLI seeds one scripted tool call (documented demo behaviour)
# and the final answer is composed from the tool result. Any other task
# gets the local provider's plain (echo) answer. With a real provider the
# agent loop runs unscripted against that provider.
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any

DEFAULT_RAG_DB = ".spanstack/ai-vectors.sqlite3"
USAGE_DB_ENV = "SPANSTACK_AI_USAGE_DB"


class _CliError(Exception):
    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


# --------------------------------------------------------------------------- #
# Shared helpers
# --------------------------------------------------------------------------- #
def _capability_names(capabilities: Any) -> list[str]:
    fields = (
        "streaming",
        "tools",
        "vision",
        "embeddings",
        "structured",
        "image_generation",
        "audio_stt",
        "audio_tts",
    )
    return [name for name in fields if getattr(capabilities, name, False)]


def key_status(provider: str) -> str:
    """Human-readable key presence for a provider. Never the key value."""
    from spanstack_ai import PROVIDER_KEY_ENV

    names = PROVIDER_KEY_ENV.get(provider, ())
    if not names:
        return "not required"
    present = [name for name in names if os.environ.get(name)]
    if present:
        return f"present ({present[0]}, value hidden)"
    return f"MISSING (set {' or '.join(names)})"


def configured_provider() -> str:
    return os.environ.get("SPANSTACK_AI_PROVIDER", "local")


def _resolve_config(args: argparse.Namespace) -> Any:
    """ProviderConfig from env, with --provider/--model/--base-url overrides.

    Overriding the provider without a model clears the env model/base-url/
    key-env (they belonged to the env provider).
    """
    from spanstack_ai import ProviderConfig

    cfg = ProviderConfig.from_env()
    provider = getattr(args, "provider", None)
    if provider and provider.lower() != cfg.provider.lower():
        cfg.provider = provider
        cfg.model = None
        cfg.base_url = None
        cfg.api_key_env = None
    if getattr(args, "model", None):
        cfg.model = args.model
    if getattr(args, "base_url", None):
        cfg.base_url = args.base_url
    cfg.provider = cfg.provider.lower()
    return cfg


def _check_provider(cfg: Any) -> None:
    from spanstack_ai import PROVIDER_KEY_ENV, list_providers

    known = list_providers()
    if cfg.provider not in known:
        raise _CliError(
            f"unknown AI provider {cfg.provider!r}; known providers: {', '.join(known)}",
            code=2,
        )
    if PROVIDER_KEY_ENV.get(cfg.provider) and not cfg.resolve_api_key():
        names = " or ".join(PROVIDER_KEY_ENV[cfg.provider])
        raise _CliError(
            f"no API key for provider {cfg.provider!r}: set {names} in the "
            "environment (keys are read from env vars only, never from "
            "arguments or files). For offline use, --provider local needs no key.",
            code=2,
        )


def _usage_db_path(args: argparse.Namespace) -> Path | None:
    value = getattr(args, "usage_db", None) or os.environ.get(USAGE_DB_ENV)
    return Path(value) if value else None


def _make_client(args: argparse.Namespace, provider_obj: Any = None) -> Any:
    from spanstack_ai import AIClient, UsageLedger, create_provider

    cfg = _resolve_config(args)
    _check_provider(cfg)
    ledger = None
    usage_db = _usage_db_path(args)
    if usage_db is not None:
        usage_db.parent.mkdir(parents=True, exist_ok=True)
        ledger = UsageLedger(usage_db)
    provider = provider_obj if provider_obj is not None else create_provider(cfg)
    return AIClient(provider, ledger=ledger, default_model=cfg.model, timeout=cfg.timeout)


def _run(fn: Any) -> int:
    """CLI boundary: turn AI/config errors into a clear message + exit code."""
    from spanstack_ai import AIError

    try:
        return int(fn())
    except _CliError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exc.code
    except AIError as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        return 1
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


# --------------------------------------------------------------------------- #
# providers / models
# --------------------------------------------------------------------------- #
def _cmd_providers(_args: argparse.Namespace) -> int:
    from spanstack_ai import create_provider, list_providers

    configured = configured_provider()
    print("Spanstack AI providers (live APIs are NOT verified; adapters are mock-tested)")
    print(f"Configured provider (SPANSTACK_AI_PROVIDER): {configured}")
    print()
    for name in list_providers():
        provider = create_provider(name)
        marker = " *" if name == configured else "  "
        caps = ", ".join(_capability_names(provider.capabilities)) or "none"
        print(f"{marker} {name}")
        print(f"     default model: {provider.default_model}")
        base_url = getattr(provider, "base_url", None)
        if base_url:
            print(f"     base URL:      {base_url}")
        print(f"     capabilities:  {caps}")
        print(f"     API key:       {key_status(name)}")
    print()
    print("* = configured. 'local' is a deterministic offline stand-in, not a real model.")
    print("Key values are never printed; set them via environment variables.")
    return 0


def _cmd_models(args: argparse.Namespace) -> int:
    def go() -> int:
        from spanstack_ai import create_provider

        cfg = _resolve_config(args)
        if args.live:
            _check_provider(cfg)
        else:
            _check_known(cfg)
        provider = create_provider(cfg)
        print(f"provider: {cfg.provider}")
        print(f"default model: {provider.default_model}")
        if cfg.model and cfg.model != provider.default_model:
            print(f"configured model (SPANSTACK_AI_MODEL/--model): {cfg.model}")
        if args.live:
            if cfg.provider == "local":
                print("models: " + ", ".join(provider.list_models()))
            else:
                print("querying provider API for its model list...")
                models = provider.list_models()
                print(f"models ({len(models)}):")
                for model in models:
                    print(f"  {model}")
        else:
            print(
                "note: offline listing only (no network call). "
                "Pass --live to query the provider API (needs its API key)."
            )
        return 0

    return _run(go)


def _check_known(cfg: Any) -> None:
    from spanstack_ai import list_providers

    known = list_providers()
    if cfg.provider not in known:
        raise _CliError(
            f"unknown AI provider {cfg.provider!r}; known providers: {', '.join(known)}",
            code=2,
        )


# --------------------------------------------------------------------------- #
# chat / embed
# --------------------------------------------------------------------------- #
def _cmd_chat(args: argparse.Namespace) -> int:
    def go() -> int:
        from spanstack_ai import Message

        client = _make_client(args)
        messages = []
        if args.system:
            messages.append(Message.system(args.system))
        messages.append(Message.user(args.message))
        if args.stream:
            for chunk in client.stream(messages):
                if chunk.delta:
                    print(chunk.delta, end="", flush=True)
            print()
        else:
            response = client.chat(messages)
            print(response.text)
            if args.verbose:
                usage = response.usage
                print(
                    f"[{response.provider}/{response.model} "
                    f"prompt={usage.prompt_tokens} completion={usage.completion_tokens} "
                    f"tokens]",
                    file=sys.stderr,
                )
        return 0

    return _run(go)


def _cmd_embed(args: argparse.Namespace) -> int:
    def go() -> int:
        client = _make_client(args)
        result = client.embed(args.text)
        vector = result.vectors[0] if result.vectors else []
        preview = ", ".join(f"{value:.4f}" for value in vector[:8])
        nonzero = [(i, v) for i, v in enumerate(vector) if v != 0.0]
        print(f"provider: {result.provider}")
        print(f"model: {result.model}")
        print(f"dimensions: {len(vector)} ({len(nonzero)} non-zero)")
        print(f"first values: [{preview}, ...]" if len(vector) > 8 else f"values: [{preview}]")
        if nonzero:
            shown = ", ".join(f"{i}:{v:.4f}" for i, v in nonzero[:8])
            print(f"first non-zero (index:value): {shown}")
        return 0

    return _run(go)


# --------------------------------------------------------------------------- #
# RAG
# --------------------------------------------------------------------------- #
def _rag_pipeline(args: argparse.Namespace, *, must_exist: bool) -> tuple[Any, Any, Path]:
    from spanstack_ai import RagPipeline, SQLiteVectorStore

    db_path = Path(args.db or DEFAULT_RAG_DB)
    if must_exist and not db_path.exists():
        raise _CliError(
            f"no RAG database at {db_path} yet — ingest documents first: "
            f"spanstack ai rag ingest <path> --db {db_path}"
        )
    db_path.parent.mkdir(parents=True, exist_ok=True)
    client = _make_client(args)
    store = SQLiteVectorStore(db_path)
    pipeline = RagPipeline(client, store, namespace=args.namespace, top_k=args.top_k)
    return pipeline, store, db_path


def _cmd_rag_ingest(args: argparse.Namespace) -> int:
    def go() -> int:
        from spanstack_ai import load_directory, load_file

        path = Path(args.path)
        if not path.exists():
            raise _CliError(f"no such file or directory: {path}")
        documents = load_directory(path) if path.is_dir() else load_file(path)
        if not documents:
            raise _CliError(
                f"no supported documents found at {path} "
                "(supported: .txt, .md, .markdown, .json, .csv)"
            )
        pipeline, store, db_path = _rag_pipeline(args, must_exist=False)
        try:
            stored = pipeline.ingest_documents(documents)
            total = store.count(args.namespace)
        finally:
            store.close()
        print(
            f"Ingested {len(documents)} document(s) from {path}: "
            f"{stored} new chunk(s) stored "
            f"({total} chunk(s) in namespace {args.namespace!r}, db {db_path})."
        )
        return 0

    return _run(go)


def _cmd_rag_ask(args: argparse.Namespace) -> int:
    def go() -> int:
        pipeline, store, db_path = _rag_pipeline(args, must_exist=True)
        try:
            if store.count(args.namespace) == 0:
                raise _CliError(
                    f"namespace {args.namespace!r} in {db_path} is empty — "
                    "ingest documents first: spanstack ai rag ingest <path>"
                )
            answer = pipeline.answer(args.question)
        finally:
            store.close()
        print(answer.text)
        if answer.sources:
            print()
            print("Sources:")
            for chunk in answer.sources:
                source = chunk.metadata.get("source", "unknown")
                print(f"  [{chunk.citation}] {source} (score {chunk.score:.3f})")
            if answer.citations:
                cited = ", ".join(f"[{n}]" for n in answer.citations)
                print(f"Citations used: {cited}")
        return 0

    return _run(go)


# --------------------------------------------------------------------------- #
# Agent (with documented local-provider demo seeding)
# --------------------------------------------------------------------------- #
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


def seed_local_tool_call(task: str) -> tuple[str, dict[str, Any]] | None:
    """Map a simple task to one scripted tool call for the local provider.

    The deterministic local provider cannot choose tools itself, so the CLI
    (and the ai-chat example) seed a calculator / datetime_now / text_stats
    call when the intent is unambiguous. Returns None otherwise — the
    agent then just answers with the local provider's plain response.
    This is demo behaviour, not model reasoning.
    """
    from spanstack_ai import safe_calculate

    percent = _PERCENT_OF.search(task)
    if percent:
        expression = f"{percent.group(1)} / 100 * {percent.group(2)}"
        return "calculator", {"expression": expression}

    lowered = task.lower()
    for pattern, symbol in _WORD_OPERATORS:
        lowered = re.sub(pattern, f" {symbol} ", lowered)
    for match in _EXPRESSION.finditer(lowered):
        expression = match.group(0).strip()
        # Keep balanced parentheses; drop a lone trailing/leading paren.
        while expression.startswith("(") and expression.count("(") > expression.count(")"):
            expression = expression[1:].strip()
        while expression.endswith(")") and expression.count(")") > expression.count("("):
            expression = expression[:-1].strip()
        if not re.search(r"\d\s*[-+*/%]\s*\(?\s*-?\d", expression):
            continue
        try:
            safe_calculate(expression)
        except Exception:  # noqa: BLE001 - not a usable expression, keep looking
            continue
        return "calculator", {"expression": " ".join(expression.split())}

    if _DATETIME_INTENT.search(task):
        return "datetime_now", {}

    stats = _TEXT_STATS_INTENT.search(task)
    if stats:
        return "text_stats", {"text": stats.group(1).strip().strip("\"'")}

    return None


def _format_tool_observation(name: str | None, observation: str) -> str:
    """Compose the demo final answer from a tool observation (local only)."""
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


def _demo_local_provider_class() -> type:
    """Build the DemoLocalProvider subclass (lazy: spanstack_ai import)."""
    from spanstack_ai import ChatRequest, ChatResponse, LocalProvider, Usage, estimate_tokens

    class DemoLocalProvider(LocalProvider):
        """LocalProvider for agent demos (CLI + ai-chat example pattern).

        Seeds one scripted tool call for simple intents, then composes the
        final answer from the tool observation. Still deterministic and
        offline — not a real model, and it says so when it has no tool.
        """

        def __init__(self, task: str, *, model: str | None = None) -> None:
            from spanstack_ai import scripted_tool_call

            seed = seed_local_tool_call(task)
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

    return DemoLocalProvider


def make_demo_local_provider(task: str, *, model: str | None = None) -> Any:
    return _demo_local_provider_class()(task, model=model)


def _cmd_agent_run(args: argparse.Namespace) -> int:
    def go() -> int:
        from spanstack_ai import Agent, default_tool_registry

        cfg = _resolve_config(args)
        _check_provider(cfg)
        provider_obj = None
        if cfg.provider == "local":
            provider_obj = make_demo_local_provider(args.task, model=cfg.model)
            if provider_obj.seeded_tool:
                print(
                    f"(local demo provider: seeding a scripted "
                    f"{provider_obj.seeded_tool} tool call — not model reasoning)",
                    file=sys.stderr,
                )
            else:
                print(
                    "(local demo provider: no simple tool intent detected; "
                    "answering directly. It is not a real model.)",
                    file=sys.stderr,
                )
        client = _make_client(args, provider_obj=provider_obj)
        agent = Agent(client, default_tool_registry(), max_steps=args.max_steps)
        result = agent.run(args.task)
        for step in result.steps:
            if step.kind == "tool":
                print(f"tool {step.tool_name}({json.dumps(step.arguments)}) -> {step.result}")
            elif step.kind == "error":
                print(f"tool error ({step.tool_name}): {step.error}")
        print(result.text)
        if args.verbose:
            usage = result.usage
            print(
                f"[stopped: {result.stopped_reason}; "
                f"prompt={usage.prompt_tokens} completion={usage.completion_tokens} tokens]",
                file=sys.stderr,
            )
        return 0 if result.stopped_reason == "final" else 1

    return _run(go)


# --------------------------------------------------------------------------- #
# usage
# --------------------------------------------------------------------------- #
def _cmd_usage(args: argparse.Namespace) -> int:
    def go() -> int:
        db_path = Path(args.db) if args.db else _usage_db_path(args)
        if db_path is None:
            print("No persisted usage ledger configured.")
            print(
                "Each `spanstack ai` invocation keeps an in-memory ledger for "
                "that session only, so there is nothing to report across runs."
            )
            print(
                f"Set {USAGE_DB_ENV}=.spanstack/ai-usage.sqlite3 (or pass "
                "--usage-db to chat/embed/rag/agent and --db here) to "
                "persist usage in SQLite."
            )
            return 0
        if not db_path.exists():
            print(f"No usage records yet: {db_path} does not exist.")
            print("Run a chat/embed/agent command with the ledger configured first.")
            return 0
        conn = sqlite3.connect(str(db_path))
        try:
            tables = {
                row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            if "ai_usage" not in tables:
                print(f"No usage records yet: {db_path} has no ai_usage table.")
                return 0
            total = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(prompt_tokens),0), "
                "COALESCE(SUM(completion_tokens),0), "
                "COALESCE(SUM(embedding_tokens),0), COALESCE(SUM(cost_usd),0) "
                "FROM ai_usage"
            ).fetchone()
            today = conn.execute(
                "SELECT COALESCE(SUM(cost_usd),0) FROM ai_usage WHERE day = date('now')"
            ).fetchone()
            by_provider = conn.execute(
                "SELECT provider, model, kind, COUNT(*), "
                "COALESCE(SUM(prompt_tokens+completion_tokens+embedding_tokens),0), "
                "COALESCE(SUM(cost_usd),0) FROM ai_usage "
                "GROUP BY provider, model, kind ORDER BY provider, model, kind"
            ).fetchall()
        finally:
            conn.close()
        print(f"Usage ledger: {db_path}")
        print(f"  records:           {total[0]}")
        print(f"  prompt tokens:     {total[1]}")
        print(f"  completion tokens: {total[2]}")
        print(f"  embedding tokens:  {total[3]}")
        print(f"  total cost (USD):  {total[4]:.6f}")
        print(f"  cost today (USD):  {today[0]:.6f}")
        print(
            "  note: costs are zero unless a price table is configured in "
            "code (AIClient price_table); token counts are provider-reported "
            "or estimated."
        )
        if by_provider:
            print("  by provider/model/kind:")
            for provider, model, kind, count, tokens, cost in by_provider:
                print(
                    f"    {provider}/{model} {kind}: {count} call(s), "
                    f"{tokens} token(s), ${cost:.6f}"
                )
        return 0

    return _run(go)


# --------------------------------------------------------------------------- #
# Parser wiring
# --------------------------------------------------------------------------- #
def _add_provider_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--provider",
        help="AI provider (default: SPANSTACK_AI_PROVIDER env or 'local')",
    )
    parser.add_argument(
        "--model", help="Model name (default: SPANSTACK_AI_MODEL or provider default)"
    )
    parser.add_argument("--base-url", help="Override the provider base URL")
    parser.add_argument(
        "--usage-db",
        help=f"SQLite file for the usage ledger (default: {USAGE_DB_ENV} env, else in-memory)",
    )


def add_ai_commands(sub: argparse._SubParsersAction) -> None:
    ai = sub.add_parser(
        "ai",
        help="AI ecosystem: providers, chat, embeddings, RAG, agents, usage (Milestone 6)",
    )
    ai_sub = ai.add_subparsers(dest="ai_command")

    providers = ai_sub.add_parser(
        "providers", help="List AI providers, capabilities and API-key presence (values hidden)"
    )
    providers.set_defaults(func=_cmd_providers)

    models = ai_sub.add_parser(
        "models", help="Show the default/configured model for a provider (offline unless --live)"
    )
    models.add_argument("--provider", help="AI provider (default: env or 'local')")
    models.add_argument("--model", help="Configured model name to report")
    models.add_argument("--base-url", help="Override the provider base URL")
    models.add_argument(
        "--live",
        action="store_true",
        help="Query the provider API for its model list (network; needs its API key)",
    )
    models.set_defaults(func=_cmd_models)

    chat = ai_sub.add_parser("chat", help="Send one chat message and print the reply")
    chat.add_argument("message", help="The user message")
    chat.add_argument("--system", help="Optional system prompt")
    chat.add_argument("--stream", action="store_true", help="Stream the reply token by token")
    chat.add_argument("--verbose", action="store_true", help="Print provider/model/usage to stderr")
    _add_provider_options(chat)
    chat.set_defaults(func=_cmd_chat)

    embed = ai_sub.add_parser("embed", help="Embed one text; print dimensions and first values")
    embed.add_argument("text", help="Text to embed")
    _add_provider_options(embed)
    embed.set_defaults(func=_cmd_embed)

    rag = ai_sub.add_parser("rag", help="Retrieval-augmented generation over your documents")
    rag_sub = rag.add_subparsers(dest="rag_command")

    ingest = rag_sub.add_parser(
        "ingest", help="Ingest a file or directory (.txt/.md/.json/.csv) into the vector store"
    )
    ingest.add_argument("path", help="File or directory to ingest")
    ingest.add_argument("--db", help=f"Vector store SQLite file (default: {DEFAULT_RAG_DB})")
    ingest.add_argument("--namespace", default="default", help="Collection name (default: default)")
    ingest.add_argument("--top-k", type=int, default=5, help=argparse.SUPPRESS)
    _add_provider_options(ingest)
    ingest.set_defaults(func=_cmd_rag_ingest)

    ask = rag_sub.add_parser(
        "ask", help="Ask a question; answer is grounded in ingested docs with [n] citations"
    )
    ask.add_argument("question", help="The question")
    ask.add_argument("--db", help=f"Vector store SQLite file (default: {DEFAULT_RAG_DB})")
    ask.add_argument("--namespace", default="default", help="Collection name (default: default)")
    ask.add_argument("--top-k", type=int, default=5, help="Chunks to retrieve (default: 5)")
    _add_provider_options(ask)
    ask.set_defaults(func=_cmd_rag_ask)

    agent = ai_sub.add_parser("agent", help="Run the tool-using agent")
    agent_sub = agent.add_subparsers(dest="agent_command")
    run = agent_sub.add_parser(
        "run",
        help="Run one agent task (calculator/datetime/text-stats tools; "
        "local provider seeds simple intents)",
    )
    run.add_argument("task", help="The task, e.g. 'what is 2*(3+4)?'")
    run.add_argument("--max-steps", type=int, default=8, help="Maximum agent steps (default: 8)")
    run.add_argument("--verbose", action="store_true", help="Print stop reason/usage to stderr")
    _add_provider_options(run)
    run.set_defaults(func=_cmd_agent_run)

    usage = ai_sub.add_parser(
        "usage", help="Report persisted token usage/cost (SQLite ledger if configured)"
    )
    usage.add_argument("--db", help=f"Usage ledger SQLite file (default: {USAGE_DB_ENV} env)")
    usage.set_defaults(func=_cmd_usage)

    def _ai_help(_args: argparse.Namespace) -> int:
        ai.print_help()
        return 0

    ai.set_defaults(func=_ai_help)

    def _rag_help(_args: argparse.Namespace) -> int:
        rag.print_help()
        return 0

    rag.set_defaults(func=_rag_help)

    def _agent_help(_args: argparse.Namespace) -> int:
        agent.print_help()
        return 0

    agent.set_defaults(func=_agent_help)


__all__ = [
    "DEFAULT_RAG_DB",
    "USAGE_DB_ENV",
    "make_demo_local_provider",
    "add_ai_commands",
    "configured_provider",
    "key_status",
    "seed_local_tool_call",
]
