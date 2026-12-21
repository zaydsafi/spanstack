// @spanstack/ai tests: mock fetch + mock SSE only. No network, no real keys.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  AIAuthError,
  AINetworkError,
  AIValidationError,
  SpanstackAIError,
  collectStream,
  createAIClient,
  parseSSEStream,
} from '../ai/src/index.js';
import { err, mockFetch, ok } from './helpers.js';

function sseResponse(chunks, status = 200) {
  // Mock a fetch Response with a web-stream-like body reader.
  const encoder = new TextEncoder();
  const queue = chunks.map((c) => encoder.encode(c));
  return {
    status,
    ok: status >= 200 && status < 300,
    headers: { get: () => 'text/event-stream' },
    body: {
      getReader() {
        return {
          async read() {
            if (!queue.length) return { done: true, value: undefined };
            return { done: false, value: queue.shift() };
          },
          releaseLock() {},
        };
      },
    },
    text: async () => chunks.join(''),
  };
}

test('chat posts message, unwraps envelope, sends bearer token', async () => {
  const fetch = mockFetch(() =>
    ok({
      text: 'hello back',
      provider: 'local',
      model: 'local-extractive-1',
      usage: { prompt_tokens: 2, completion_tokens: 3, embedding_tokens: 0 },
    }),
  );
  const ai = createAIClient({ baseUrl: 'http://api.test/', fetch, token: 'app-token' });
  const reply = await ai.chat('hello', { system: 'be brief' });
  assert.equal(reply.text, 'hello back');
  assert.equal(reply.provider, 'local');
  assert.equal(fetch.calls[0].url, 'http://api.test/api/ai/chat');
  assert.equal(fetch.calls[0].init.method, 'POST');
  assert.equal(fetch.calls[0].init.headers.Authorization, 'Bearer app-token');
  assert.deepEqual(JSON.parse(fetch.calls[0].init.body), {
    message: 'hello',
    system: 'be brief',
  });
});

test('chat accepts a messages array and async token getter', async () => {
  const fetch = mockFetch(() => ok({ text: 'ok', provider: 'local', model: 'm', usage: {} }));
  const ai = createAIClient({ fetch, token: async () => 'tok-2' });
  await ai.chat([{ role: 'user', content: 'hi' }], { model: 'm' });
  assert.equal(fetch.calls[0].init.headers.Authorization, 'Bearer tok-2');
  assert.deepEqual(JSON.parse(fetch.calls[0].init.body), {
    messages: [{ role: 'user', content: 'hi' }],
    model: 'm',
  });
});

test('stream parses SSE deltas across chunk boundaries', async () => {
  const fetch = mockFetch(() =>
    sseResponse([
      ': heartbeat\n\n',
      'data: {"delta":"Hel',
      'lo "}\n\ndata: {"delta":"world"}\n\n',
      'event: done\ndata: {"done":true,"usage":{"prompt_tokens":1,"completion_tokens":2,"embedding_tokens":0}}\n\n',
    ]),
  );
  const ai = createAIClient({ baseUrl: 'http://api.test', fetch });
  const { text, chunks, usage } = await collectStream(ai.stream('hi'));
  assert.equal(text, 'Hello world');
  assert.equal(chunks.length, 3);
  assert.equal(chunks.at(-1).done, true);
  assert.equal(usage.completion_tokens, 2);
  assert.equal(fetch.calls[0].url, 'http://api.test/api/ai/chat/stream');
});

test('parseSSEStream handles [DONE], CRLF and plain-text data', async () => {
  const events = [];
  for await (const event of parseSSEStream(
    'data: {"delta":"a"}\r\n\r\ndata: plain\r\n\r\ndata: [DONE]\r\n\r\n',
  )) {
    events.push(event);
  }
  assert.deepEqual(events, [{ delta: 'a' }, { delta: 'plain' }, { done: true }]);
});

test('stream falls back to response.text() when there is no body stream', async () => {
  const fetch = mockFetch(() => ({
    status: 200,
    ok: true,
    headers: { get: () => 'text/event-stream' },
    body: null,
    text: async () => 'data: {"delta":"x"}\n\ndata: {"done":true}\n\n',
  }));
  const ai = createAIClient({ fetch });
  const { text } = await collectStream(ai.stream('hi'));
  assert.equal(text, 'x');
});

test('ragAsk and agentRun map options to the wire contract', async () => {
  const fetch = mockFetch((url) => {
    if (url.endsWith('/api/ai/rag/ask')) {
      return ok({
        text: 'Spanstack connects everything [1].',
        sources: [{ citation: 1, source: 'spanstack.txt', score: 0.9, text: '...' }],
        citations: [1],
      });
    }
    return ok({
      text: 'The result is 14.',
      steps: [{ kind: 'tool', tool_name: 'calculator', arguments: { expression: '2*(3+4)' } }],
      stopped_reason: 'final',
      usage: { prompt_tokens: 5, completion_tokens: 5, embedding_tokens: 0 },
    });
  });
  const ai = createAIClient({ baseUrl: 'http://api.test', fetch });

  const answer = await ai.ragAsk('What is Spanstack?', { namespace: 'docs', topK: 3 });
  assert.deepEqual(answer.citations, [1]);
  assert.equal(answer.sources[0].source, 'spanstack.txt');
  assert.deepEqual(JSON.parse(fetch.calls[0].init.body), {
    question: 'What is Spanstack?',
    namespace: 'docs',
    top_k: 3,
  });

  const run = await ai.agentRun('what is 2*(3+4)?', { maxSteps: 4 });
  assert.equal(run.text, 'The result is 14.');
  assert.equal(run.steps[0].tool_name, 'calculator');
  assert.deepEqual(JSON.parse(fetch.calls[1].init.body), {
    task: 'what is 2*(3+4)?',
    max_steps: 4,
  });
});

test('usage GETs the usage endpoint', async () => {
  const fetch = mockFetch(() =>
    ok({ records: 3, prompt_tokens: 10, completion_tokens: 12, embedding_tokens: 4, total_cost_usd: 0 }),
  );
  const ai = createAIClient({ baseUrl: 'http://api.test', fetch });
  const usage = await ai.usage();
  assert.equal(usage.records, 3);
  assert.equal(fetch.calls[0].init.method, 'GET');
  assert.equal(fetch.calls[0].url, 'http://api.test/api/ai/usage');
});

test('typed errors: 422 fields, 401 auth, 500 generic, network failure', async () => {
  const validation = createAIClient({
    fetch: mockFetch(() => err(422, 'Validation failed', { errors: { message: ['required'] } })),
  });
  await assert.rejects(validation.chat(''), (error) => {
    assert.ok(error instanceof AIValidationError);
    assert.deepEqual(error.fields, { message: ['required'] });
    return true;
  });

  const auth = createAIClient({ fetch: mockFetch(() => err(401, 'Unauthenticated')) });
  await assert.rejects(auth.chat('hi'), AIAuthError);

  const generic = createAIClient({ fetch: mockFetch(() => err(500, 'boom')) });
  await assert.rejects(generic.usage(), (error) => {
    assert.ok(error instanceof SpanstackAIError);
    assert.equal(error.status, 500);
    assert.equal(error.code, 'http_500');
    return true;
  });

  const offline = createAIClient({
    fetch: async () => {
      throw new Error('connection refused');
    },
  });
  await assert.rejects(offline.chat('hi'), AINetworkError);
});

test('stream surfaces HTTP errors as typed errors', async () => {
  const ai = createAIClient({ fetch: mockFetch(() => err(401, 'Unauthenticated')) });
  await assert.rejects(collectStream(ai.stream('hi')), AIAuthError);
});

test('custom endpoints are honored', async () => {
  const fetch = mockFetch(() => ok({ text: 'ok', provider: 'local', model: 'm', usage: {} }));
  const ai = createAIClient({ fetch, endpoints: { chat: '/custom/chat' } });
  await ai.chat('hi');
  assert.equal(fetch.calls[0].url, '/custom/chat');
});
