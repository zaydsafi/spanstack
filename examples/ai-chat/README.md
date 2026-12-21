# Spanstack ai-chat example

Zero-install AI demo (Milestone 6): one Python backend serves the chat
UI, the AI endpoints, **and** the `@spanstack/ai` JS SDK sources (under
`/sdk`), so the browser imports the real SDK with no npm install and no
build step. Sample documents are ingested into an in-memory vector store
at startup for RAG.

## Run

From the repository root:

```bash
uv run spanstack dev --app examples/ai-chat/backend/app.py:app
```

Open http://127.0.0.1:8000/ — try Chat, Stream, RAG ask
(“What is the slogan of Spanstack?”) and Agent (“what is 2*(3+4)?”,
“what time is it?”).

## Demo mode vs a real provider

By default the backend uses the **local** provider: a deterministic
offline stand-in, **not a real model**. Chat echoes your message, RAG
answers are extractive sentences from the sample docs with `[n]`
citations, and the agent seeds one scripted tool call for simple
calculator/datetime/text-stats intents. The UI says so in a banner.

To use a real provider, set the provider and its API key in the
**server environment** (keys are read from env vars only — never commit
them, never send them from the browser):

```bash
export SPANSTACK_AI_PROVIDER=openai        # or anthropic/gemini/mistral/groq/cohere/ollama/...
export OPENAI_API_KEY=...               # the key var for your provider
# export SPANSTACK_AI_MODEL=...            # optional model override
uv run spanstack dev --app examples/ai-chat/backend/app.py:app
```

Key variables per provider: `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`,
`GEMINI_API_KEY` (or `GOOGLE_API_KEY`), `MISTRAL_API_KEY`,
`GROQ_API_KEY`, `COHERE_API_KEY`, `HF_TOKEN`. Ollama / LM Studio /
llama.cpp / local need no key. If the configured provider's key is
missing, the UI still loads and AI endpoints return a clear `503`
explaining what to set (the key value is never printed or returned).

> Live provider APIs are **not verified** in Milestone 6: the adapters
> are tested against mock transports with documented request/response
> shapes. Configuring a real provider here will call that provider.

Optional environment:

| Variable | Default |
| --- | --- |
| `SPANSTACK_AI_PROVIDER` | `local` (offline demo) |
| `SPANSTACK_AI_MODEL` | provider default model |
| `SPANSTACK_AI_BASE_URL` | provider default base URL |
| `SPANSTACK_AI_USAGE_DB` | unset (in-memory usage ledger; set a SQLite path to persist) |
| `SPANSTACK_ENV` | `development` |

## Endpoints

All JSON responses use the Spanstack envelope `{success, data}` /
`{success: false, error: {status, message}, errors?}`.

| Endpoint | Body → result |
| --- | --- |
| `POST /api/ai/chat` | `{message, system?, model?}` (or `{messages: [...]}`) → `{text, provider, model, demo, usage}` |
| `POST /api/ai/chat/stream` | same body → SSE `data: {"delta": ...}` chunks, final `{"done": true, "usage": ...}` |
| `POST /api/ai/rag/ask` | `{question, namespace?, top_k?}` → `{text, citations, sources: [{citation, source, score, text}]}` |
| `POST /api/ai/agent` | `{task, max_steps?}` → `{text, steps (trace), stopped_reason, seeded_tool, usage}` |
| `GET /api/ai/usage` | token/cost totals (costs are zero unless a price table is configured in code) |
| `GET /api/health` | provider/model/demo flag, RAG chunk count, config error if any |

Validation failures return `422` with per-field `errors`. Providers
without embeddings (e.g. Anthropic, Groq) return `501` for RAG ask.

## What's inside

- `backend/app.py` — `Application` + spanstack-ai wiring (shared client and
  usage ledger, sample-doc RAG ingest at startup, local demo agent
  seeding), `/sdk/*` static mount of `packages/spanstack-frontend/js`,
  app shell rendered from `frontend/index.spans` (`.spans` view) with
  SPA fallback, static assets served as files.
- `frontend/` — `index.spans` (app-shell view) + `main.js` + `styles.css`, Spanstack brand
  (Midnight Navy `#101426`, Indigo `#6366F1`, Violet `#8B5CF6`, Cyan
  `#06B6D4`, Connected-S inline SVG). Imports
  `createAIClient` from `/sdk/ai/src/index.js`.
- `sample-docs/` — bundled documents ingested for RAG at startup
  (Spanstack / AI-ecosystem / getting-started excerpts).
- `tests/test_ai_chat.py` — contract tests via `TestClient` (health/UI/
  SDK serving, chat, SSE stream, RAG citations, agent trace, usage).
  Run with the repo test suite or
  `uv run pytest examples/ai-chat/tests -q`.
