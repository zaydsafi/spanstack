# @spanstack/ai

> **Unpublished.** The `@spanstack` npm scope has **not** been verified or
> claimed, and these packages are not on npm. Use them via `file:`
> references to this repository (see `../README.md`) until publishing is
> sorted out. Version `0.13.0-alpha`.

Zero-dependency ESM client for the Spanstack AI endpoints (Milestone 6).
Provider API keys stay on the server — this client never sees them. The
optional `token` is your app's auth token (e.g. from `@spanstack/auth`),
sent as `Authorization: Bearer <token>`.

```js
import { createAIClient, collectStream } from '@spanstack/ai';

const ai = createAIClient({
  baseUrl: 'http://localhost:8000',
  token: () => localStorage.getItem('access_token'), // optional
});

const reply = await ai.chat('Hello', { system: 'Be brief.' });
console.log(reply.text, reply.provider, reply.model, reply.usage);

for await (const chunk of ai.stream('Tell me more')) {
  if (chunk.delta) process.stdout.write(chunk.delta);
}
// or: const { text, usage } = await collectStream(ai.stream('Tell me more'));

const answer = await ai.ragAsk('What is Spanstack?');
console.log(answer.text);        // grounded answer with [n] citations
console.log(answer.sources);     // [{ citation, source, score, text }]
console.log(answer.citations);   // [1]

const run = await ai.agentRun('what is 2*(3+4)?');
console.log(run.text, run.steps, run.stopped_reason);

console.log(await ai.usage());   // token/cost totals from the backend
```

## Wire contract

Responses use the Spanstack envelope `{ success, data }` /
`{ success: false, error: { status, message }, errors? }`; the client
unwraps `data` and throws typed errors (`SpanstackAIError`,
`AIValidationError` with `.fields`, `AIAuthError`, `AINetworkError`,
`AITimeoutError`).

| Method | Endpoint | Body → result |
| --- | --- | --- |
| `chat(message, {system, model})` | `POST /api/ai/chat` | `{message}` → `{text, provider, model, usage}` |
| `stream(message, ...)` | `POST /api/ai/chat/stream` | SSE `data: {"delta": ...}` chunks, final `{"done": true, "usage": ...}` |
| `ragAsk(question, {namespace, topK})` | `POST /api/ai/rag/ask` | `{question}` → `{text, sources, citations}` |
| `agentRun(task, {maxSteps})` | `POST /api/ai/agent` | `{task}` → `{text, steps, stopped_reason, usage}` |
| `usage()` | `GET /api/ai/usage` | token/cost totals |

`chat`/`stream` also accept a messages array
(`[{role: 'user', content: 'hi'}]`). Endpoint paths are overridable via
`{ endpoints: { chat: '/...', ... } }`; `fetch` and `timeout` (ms,
default 30000, 0 disables) are injectable.

The reference backend is `examples/ai-chat` in this repository. By
default it runs the deterministic **local** provider — an offline
stand-in, **not a real model** — until the server is configured with a
real provider and its API key in the environment.
