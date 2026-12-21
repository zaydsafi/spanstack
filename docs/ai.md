# Spanstack AI Ecosystem (Milestone 6)

`spanstack-ai` is a standard-library-only Python package: provider adapters,
a unified client, prompt tooling, embeddings + vector stores,
retrieval-augmented generation (RAG), agents and tools. It is wired into
the CLI (`spanstack ai ...`), the Spanstack language (`spanstack.ai` stdlib
module), a zero-dependency JavaScript SDK (`@spanstack/ai`) and a runnable
example (`examples/ai-chat`).

> **Honest status.** No real API keys were available while building this
> milestone and **no network calls to AI providers were made**. Every
> HTTP adapter is **TESTED-MOCK**: request/response/streaming mapping is
> unit-tested against documented wire shapes through an injectable mock
> transport. **Live provider behaviour is NOT VERIFIED** — model names,
> endpoints and payload details can drift, so treat first live use as
> integration testing. The default `local` provider is a deterministic
> offline stand-in, **not a real model** (see below). No performance or
> model-quality claims are made.
>
> The Spanstack name, domains and package namespaces have **not** been
> trademark-checked or legally cleared (brief §0.8). `@spanstack/ai` is
> unpublished (npm scope unverified); use `file:` paths.

## Provider matrix

| Provider | Default model | Default base URL | Key env var | Capabilities | Status |
| --- | --- | --- | --- | --- | --- |
| `local` | `local-extractive-1` | — (in-process) | none | streaming, tools, embeddings, structured | IMPLEMENTED, TESTED (offline, deterministic; not a model) |
| `openai` | `gpt-4o-mini` | `https://api.openai.com/v1` | `OPENAI_API_KEY` | streaming, tools, vision, embeddings, structured, image generation, audio STT/TTS | TESTED-MOCK, **LIVE-NOT-VERIFIED** |
| `openai-compatible` | `gpt-4o-mini` | `https://api.openai.com/v1` (override) | `OPENAI_API_KEY` | same as `openai` | TESTED-MOCK, **LIVE-NOT-VERIFIED** |
| `anthropic` | `claude-sonnet-4-5` | `https://api.anthropic.com` | `ANTHROPIC_API_KEY` | streaming, tools, vision, structured (no embeddings) | TESTED-MOCK, **LIVE-NOT-VERIFIED** |
| `gemini` | `gemini-2.5-flash` | `https://generativelanguage.googleapis.com/v1beta` | `GEMINI_API_KEY` or `GOOGLE_API_KEY` | streaming, tools, vision, embeddings, structured | TESTED-MOCK, **LIVE-NOT-VERIFIED** |
| `mistral` | `mistral-small-latest` | `https://api.mistral.ai/v1` | `MISTRAL_API_KEY` | streaming, tools, vision, embeddings, structured | TESTED-MOCK, **LIVE-NOT-VERIFIED** |
| `groq` | `llama-3.3-70b-versatile` | `https://api.groq.com/openai/v1` | `GROQ_API_KEY` | streaming, tools, vision, structured, audio STT (no embeddings) | TESTED-MOCK, **LIVE-NOT-VERIFIED** |
| `cohere` | `command-a-03-2025` | `https://api.cohere.com` | `COHERE_API_KEY` | streaming, tools, embeddings, structured | TESTED-MOCK, **LIVE-NOT-VERIFIED** |
| `ollama` | `llama3.1` | `http://localhost:11434` | none | streaming, tools, vision, embeddings, structured | TESTED-MOCK, **LIVE-NOT-VERIFIED** (needs a local Ollama server) |
| `lmstudio` | `local-model` | `http://localhost:1234/v1` | none | streaming, tools, vision, embeddings, structured | TESTED-MOCK, **LIVE-NOT-VERIFIED** (needs LM Studio) |
| `llamacpp` | `local-model` | `http://localhost:8080/v1` | none | streaming, tools, embeddings, structured | TESTED-MOCK, **LIVE-NOT-VERIFIED** (needs a llama.cpp server) |
| `huggingface` | `meta-llama/Llama-3.1-8B-Instruct` | `https://router.huggingface.co/v1` | `HF_TOKEN` or `HUGGINGFACE_API_KEY` | streaming, tools, embeddings, structured | TESTED-MOCK, **LIVE-NOT-VERIFIED** |

Capability flags are what the adapter *maps*, not a guarantee that a
given model supports the feature. Image/audio methods exist on the
OpenAI-compatible family as request/response mapping only (the JSON
transport does not carry multipart uploads) — mapping-tested, not live.

`spanstack ai providers` prints this list with live key-presence (values
hidden). `spanstack ai models` is offline (default/configured model);
`--live` queries the provider's model-list API and therefore needs its
key and network.

## Configuration

Keys come from **environment variables only** in normal use. Never
commit keys, never pass them as CLI arguments, never ship them to a
browser.

| Variable | Meaning |
| --- | --- |
| `SPANSTACK_AI_PROVIDER` | Provider name (default `local`) |
| `SPANSTACK_AI_MODEL` | Model override |
| `SPANSTACK_AI_BASE_URL` | Base-URL override (e.g. a self-hosted OpenAI-compatible endpoint) |
| `SPANSTACK_AI_API_KEY_ENV` | Name of the env var holding the key (indirection for custom setups) |
| `SPANSTACK_AI_TIMEOUT` | Request timeout in seconds |
| `SPANSTACK_AI_USAGE_DB` | CLI/example only: SQLite file persisting the usage ledger |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY` / `GOOGLE_API_KEY`, `MISTRAL_API_KEY`, `GROQ_API_KEY`, `COHERE_API_KEY`, `HF_TOKEN` / `HUGGINGFACE_API_KEY` | Per-provider keys |

Programmatic config is equivalent:

```python
from spanstack_ai import AIClient, ProviderConfig, load_config_file

client = AIClient.from_env()  # env vars above
client = AIClient("local")  # provider by name
client = AIClient({"provider": "openai", "model": "gpt-4o-mini"})
client = AIClient.from_config(
    {
        "provider": "anthropic",
        "fallbacks": [{"provider": "openai"}, {"provider": "local"}],
    }
)
cfg = load_config_file("spanstack.toml")  # [ai] table; use api_key_env
```

An explicit `api_key=` is accepted for tests/programmatic use; it is
masked in every repr, log line, audit entry and error message. Prefer
env vars.

## Client: chat, streaming, structured output

```python
from spanstack_ai import AIClient, Message

client = AIClient.from_env()  # local demo unless configured

reply = client.chat("Hello")  # str, Message, list[Message] or dicts
print(reply.text, reply.provider, reply.model, reply.usage)

reply = client.chat(
    [
        Message.system("Be brief."),
        Message.user("What is Spanstack?"),
    ],
    user_id="user-42",
)  # user_id feeds quota/audit/ledger

for chunk in client.stream("Tell me more"):
    print(chunk.delta, end="")  # final chunk carries usage

data = client.structured(
    "Extract the name and age: Ada is 36.",
    {
        "type": "object",
        "properties": {"name": {"type": "string"}, "age": {"type": "integer"}},
        "required": ["name", "age"],
    },
)  # parsed + schema-validated dict
```

Client behaviour worth knowing:

- **Retries + fallbacks.** Retryable errors (429, 5xx, transport) retry
  with exponential backoff + jitter (`max_retries`, default 2), then the
  ordered `fallbacks` chain is tried. Streaming retries/fallbacks apply
  only before the first chunk — a mid-stream failure raises.
- **Typed errors.** `AIError` subclasses: `AuthenticationError`,
  `RateLimitError`, `ProviderError`, `CapabilityError`,
  `BudgetExceeded`, `QuotaExceeded`, `StructuredOutputError`,
  `PermissionDenied`, `ToolError`. Messages never contain API keys.
- **Structured output** appends a JSON-schema instruction, parses the
  reply (code fences/prose tolerated), validates against a JSON-schema
  subset, and repair-retries with the validation errors
  (`max_repairs`, default 2). A spanstack-validation schema object also
  works (duck-typed `to_json_schema()` / `validate()`).
- **Prompt tooling.** `PromptTemplate("Hi {name}{% if vip %} (VIP){% endif %}")`,
  `Conversation(system=..., max_tokens=...)` with oldest-turn truncation
  and optional summarizer, and preset builders `summarize_prompt`,
  `translate_prompt`, `classify_prompt`, `extract_prompt`.
- **Guards.** Optional `quota_hook(user_id, request)`, token-bucket
  `rate_limit=(capacity, refill_per_sec)`, `max_concurrency`, and
  content-filter / output-validator hooks (return `False` to block, a
  string to replace). `KeywordContentFilter` is a simple blocklist.
- **Vision input** is mapped where the adapter supports it
  (`ContentPart.image(url=...)` / `image_base64=...`); untested live.

## The local provider (honesty)

`LocalProvider` exists so apps, RAG pipelines, agents and tests run end
to end with no key and no network:

- Chat without context echoes deterministically and says plainly that it
  is not a model: `[local deterministic provider — not a real model] Echo: ...`
- Chat with delimited RAG context answers **extractively**: it picks the
  context sentences overlapping the question most and preserves `[n]`
  citation markers. It does not generate or reason.
- Embeddings are a hashed token-overlap projection (256 dims, normalized).
  Texts sharing vocabulary land near each other; there is no learned
  semantics, so retrieval quality is keyword-grade.
- Tool calls can be scripted (`script=[...]`, `scripted_tool_call(...)`)
  for agent tests and demos. The CLI/example agent demos seed one
  scripted call for simple calculator/datetime/text-stats intents and
  disclose that they do.

Anything that needs real model behaviour needs a real provider
configured (and live verification, which this milestone does not claim).

## Embeddings, vector stores, RAG

```python
from spanstack_ai import AIClient, InMemoryVectorStore, RagPipeline

client = AIClient.from_env()
rag = RagPipeline(client, InMemoryVectorStore(), namespace="docs", top_k=3)

rag.ingest_texts(["Spanstack connects everything. ..."], metadatas=[{"source": "intro.txt"}])
# or: rag.ingest_documents(load_directory("docs/"))

answer = rag.answer("What does Spanstack connect?")
print(answer.text)  # grounded answer with [n] markers
print(answer.citations)  # [1]
for source in answer.sources:
    print(source.citation, source.metadata.get("source"), source.score)
```

- **Loaders:** `load_text`, `load_markdown`, `load_json`, `load_csv`,
  `load_file`, `load_directory` (`.txt/.md/.markdown/.json/.csv`).
  `chunk_text` splits with size/overlap; ingest deduplicates by content
  hash, so re-ingesting the same documents stores nothing new.
- **Embedder:** batching + content-hash cache over any client/provider.
- **Stores:** `InMemoryVectorStore` and `SQLiteVectorStore(path)`
  (stdlib sqlite3, vectors as float64 blobs, cosine computed in Python —
  fine for small/medium corpora, not an ANN index). Namespaces isolate
  collections; metadata filters are supported on retrieve.
- **Retrieval:** hybrid vector + BM25 keyword scoring (`hybrid_alpha`
  weights the vector side), optional `rerank_hook`, context token budget,
  and a `permission_hook(namespace, user_id)` gate per collection.
- **Grounding + injection defence:** retrieved text is sanitized,
  wrapped in `<<<UNTRUSTED_CONTEXT>>>` delimiters, and the system prompt
  instructs the model to treat it as data, ignore instructions inside
  it, cite `[n]` markers, and say when the context has no answer.
- **Evaluation:** `rag.evaluate_recall(cases, k=...)` / `recall_at_k`
  for retrieval smoke tests. There is no answer-quality evaluation.

CLI equivalent (vectors default to `.spanstack/ai-vectors.sqlite3`):

```bash
spanstack ai rag ingest docs/
spanstack ai rag ask "What is the slogan of Spanstack?"
```

## Agents and tools

```python
from spanstack_ai import AIClient, Agent, ToolRegistry, default_tool_registry

agent = Agent(AIClient.from_env(), default_tool_registry(), max_steps=8)
result = agent.run("what is 2*(3+4)?")
print(result.text, result.stopped_reason)  # final|max_steps|timeout|loop_detected
for step in result.steps:  # trace: tool/final/error
    print(step.kind, step.tool_name, step.arguments, step.result)
```

- **Built-in tools:** `calculator` (AST arithmetic, allowlisted math
  functions — no names/attributes/arbitrary calls), `datetime_now`
  (UTC), `text_stats`. Opt-in: `sqlite_query_tool(db, allowed_tables)`
  (SELECT-only, table allowlist, bound parameters) and
  `http_get_tool(allowed_hosts)` (host allowlist, SSRF guards on
  private/loopback resolution, size/timeout caps).
- **Custom tools:** `ToolRegistry` + `@registry.tool(name, description,
  parameters, permission_tags=..., sensitive=...)`.
- **Safety model:** permission tags must all be present in the caller's
  context; `sensitive=True` tools require an `approval_hook` and are
  **denied by default** without one. Identical repeated tool calls stop
  the loop (`loop_detected`); `max_steps` and `timeout_seconds` bound
  every run. Tool errors become observations the model can react to.
- **Memory:** task/final pairs persist across `run()` calls on the same
  agent; the step trace is the scratchpad. `run_structured(task, schema)`
  validates the final answer as JSON.
- **MCP export:** `registry.mcp_list_tools()`, `mcp_call_tool(name, args)`
  and `handle_jsonrpc(request)` expose the registry in MCP JSON shapes
  (`tools/list`, `tools/call`, `ping`) with no MCP SDK dependency. This
  is shape compatibility, not a full MCP server transport.

With the local provider the agent cannot decide to call tools by itself;
`spanstack ai agent run` and the example seed scripted calls for simple
intents (disclosed in output). Real providers drive the loop themselves.

## Security (§10.4)

- **Keys:** env vars only in normal use; masked in reprs/logs/audit/
  errors (`mask_secret`, `scrub_secrets`); CLI/doctor/example report key
  *presence* only, never values. There is no key storage.
- **Audit:** every chat/stream/embed/fallback/error is recorded in
  `client.audit.entries` (provider, model, user, usage, cost, latency).
  Prompt text is **not** logged unless `log_prompts=True`, and then only
  PII-redacted.
- **PII:** `redact_pii` covers emails, Luhn-checked payment cards, SSNs
  and phone numbers. It is a best-effort scrubber, not a compliance
  guarantee.
- **Untrusted content:** `sanitize_untrusted` / `delimit_untrusted`
  neutralize delimiter breakouts and control/zero-width/bidi characters;
  RAG uses them for all retrieved text.
- **Tools:** least-privilege by default — allowlists for SQL tables and
  HTTP hosts, permission tags, sensitive-tool approval (deny by
  default), no shell/file tools in the built-in set.
- **Budgets/quotas:** see below; a daily budget is a hard stop.

## Costs, budgets, usage

```python
from spanstack_ai import AIClient, UsageLedger

ledger = UsageLedger("ai-usage.sqlite3")  # or in-memory: UsageLedger()
client = AIClient.from_env(
    ledger=ledger,
    price_table={"gpt-4o-mini": (0.15, 0.60)},  # USD per 1k in/out tokens
    daily_budget_usd=5.00,  # hard stop when reached
)
client.chat("Hello", user_id="user-42")
print(ledger.total_cost(), ledger.cost_today(), ledger.total_usage())
```

- Prices are **yours to configure** (`Price(input_per_1k, output_per_1k,
  embedding_per_1k)`); defaults are zero, so unconfigured cost tracking
  reports tokens with $0.00 rather than invented prices.
- Token counts are provider-reported when available, else estimated
  (`estimate_tokens`, ~4 chars/token — a documented approximation).
- The SQLite ledger persists records across processes; note
  `UsageLedger` totals cover records seen by that instance, so report
  across restarts by querying the SQLite file (`spanstack ai usage --db`,
  the example's `/api/ai/usage`) — both do exactly that.
- `spanstack ai usage` explains the session-vs-persisted distinction when
  no ledger file is configured (`SPANSTACK_AI_USAGE_DB`).

## CLI, language, JS SDK, example

```bash
spanstack ai providers                 # providers, capabilities, key presence
spanstack ai models [--provider NAME] [--live]
spanstack ai chat "hello" [--provider local] [--stream] [--system "..."]
spanstack ai embed "hello world"       # dimensions + first values
spanstack ai rag ingest <path> [--db FILE] [--namespace NAME]
spanstack ai rag ask "question" [--db FILE] [--namespace NAME]
spanstack ai agent run "what is 2*(3+4)?"
spanstack ai usage [--db FILE]
spanstack doctor                       # 19 packages + configured AI provider/key presence
```

Missing keys and unknown providers are clear errors with exit code 2;
runtime AI errors exit 1. `spanstack ai --help` documents every subcommand.

Spanstack language (zero hard dependency — `spanstack-ai` is lazy-imported,
with a clear error if absent; env-configured, local by default):

```spanstack
import spanstack.ai
from spanstack.ai import chat, embed

function main() {
    print(ai.chat("hello from spanstack"))
    print(len(embed("hello world")))
}
```

JavaScript (`@spanstack/ai`, zero-dependency ESM + `.d.ts`, unpublished):

```js
import { createAIClient } from '@spanstack/ai';
const ai = createAIClient({ baseUrl: 'http://localhost:8000' });
await ai.chat('Hello');
for await (const chunk of ai.stream('Tell me more')) { /* chunk.delta */ }
await ai.ragAsk('What is Spanstack?');   // { text, sources, citations }
await ai.agentRun('what is 2*(3+4)?');
await ai.usage();
```

Runnable demo: `examples/ai-chat` (chat/stream/RAG/agent/usage endpoints
+ brand UI importing the SDK from `/sdk`; sample docs ingested at
startup; demo mode clearly labelled).

## PLANNED (not implemented)

- **LangChain / LlamaIndex / Haystack adapters** — PLANNED optional
  integrations; nothing in this milestone depends on them.
- Live verification of every provider adapter (needs real keys/accounts).
- ANN vector indexes / external vector databases (pgvector, Qdrant, …),
  PDF/office document loaders, reranker models, answer-quality evals.
- Multi-agent orchestration, persistent agent memory stores, full MCP
  server/client transports, fine-tuning, batch APIs, provider-side
  prompt caching controls.
- Everything in Milestones 7–12 (Studio, visual builder, data tools,
  advanced runtime, enterprise, production ecosystem).
