// @spanstack/ai — zero-dependency AI client for Spanstack backends (Milestone 6).
//
//   import { createAIClient } from '@spanstack/ai';
//   const ai = createAIClient({ baseUrl: 'http://localhost:8000' });
//   const reply = await ai.chat('Hello');
//   for await (const chunk of ai.stream('Tell me more')) {
//     process.stdout.write(chunk.delta);
//   }
//   const answer = await ai.ragAsk('What is Spanstack?');   // { text, sources, citations }
//   const run = await ai.agentRun('what is 2*(3+4)?');   // { text, steps, ... }
//   const usage = await ai.usage();
//
// Wire contract (see examples/ai-chat): Spanstack envelope { success, data } /
// { success: false, error: { status, message }, errors? }.
//   POST /api/ai/chat         { message, system?, model? }   -> { text, provider, model, usage }
//   POST /api/ai/chat/stream  same body, SSE: data: {"delta": "..."} ...,
//                             final data: {"done": true, "usage": {...}}
//   POST /api/ai/rag/ask      { question, namespace?, top_k? }
//                             -> { text, sources: [{citation, source, score, text}], citations }
//   POST /api/ai/agent        { task, max_steps? } -> { text, steps, stopped_reason, usage }
//   GET  /api/ai/usage        -> usage totals for the backend process
//
// The default backend provider is the deterministic local stand-in (not a
// real model) unless the server is configured with a real provider + key.
// No API keys ever live in this client: `token` is your app's auth token
// (e.g. from @spanstack/auth), sent as `Authorization: Bearer <token>`.

export class SpanstackAIError extends Error {
  /**
   * @param {string} message
   * @param {{status?: number, code?: string, body?: unknown, cause?: unknown}} [options]
   */
  constructor(message, options = {}) {
    super(message);
    this.name = 'SpanstackAIError';
    this.status = options.status ?? 0;
    this.code = options.code ?? 'ai_error';
    this.body = options.body ?? null;
    if (options.cause !== undefined) this.cause = options.cause;
  }
}

/** HTTP 422 with per-field messages: `error.fields = { message: ['...'] }`. */
export class AIValidationError extends SpanstackAIError {
  constructor(message, options = {}) {
    super(message, { ...options, status: options.status ?? 422, code: 'validation_error' });
    this.name = 'AIValidationError';
    /** @type {Record<string, string[]>} */
    this.fields = options.fields ?? {};
    this.errors = this.fields;
  }
}

/** HTTP 401/403 (missing/invalid app auth token). */
export class AIAuthError extends SpanstackAIError {
  constructor(message, options = {}) {
    super(message, { ...options, status: options.status ?? 401, code: 'auth_error' });
    this.name = 'AIAuthError';
  }
}

/** fetch itself rejected (DNS, connection refused, CORS, offline...). */
export class AINetworkError extends SpanstackAIError {
  constructor(message, options = {}) {
    super(message, { ...options, status: 0, code: 'network_error' });
    this.name = 'AINetworkError';
  }
}

/** The client-side timeout elapsed before a response arrived. */
export class AITimeoutError extends SpanstackAIError {
  constructor(message, options = {}) {
    super(message, { ...options, status: 0, code: 'timeout' });
    this.name = 'AITimeoutError';
    this.timeout = options.timeout ?? null;
  }
}

/** Build the right typed error from a parsed response body (envelope-aware). */
export function aiErrorFromResponse(status, body) {
  const envelopeError =
    body && typeof body === 'object' && body.error && typeof body.error === 'object'
      ? body.error
      : null;
  const message =
    (envelopeError && typeof envelopeError.message === 'string' && envelopeError.message) ||
    (body && typeof body === 'object' && typeof body.message === 'string' && body.message) ||
    `AI request failed with status ${status}`;
  if (status === 422) {
    const raw =
      body && typeof body === 'object' && body.errors && typeof body.errors === 'object'
        ? body.errors
        : {};
    const fields = {};
    for (const [field, messages] of Object.entries(raw)) {
      fields[field] = Array.isArray(messages) ? messages.map(String) : [String(messages)];
    }
    return new AIValidationError(message, { status, body, fields });
  }
  if (status === 401 || status === 403) return new AIAuthError(message, { status, body });
  return new SpanstackAIError(message, { status, body, code: `http_${status}` });
}

const DEFAULT_ENDPOINTS = {
  chat: '/api/ai/chat',
  stream: '/api/ai/chat/stream',
  ragAsk: '/api/ai/rag/ask',
  agentRun: '/api/ai/agent',
  usage: '/api/ai/usage',
};

function joinUrl(baseUrl, path) {
  if (/^https?:\/\//i.test(path)) return path;
  if (!baseUrl) return path;
  return `${baseUrl.replace(/\/+$/, '')}${path.startsWith('/') ? path : `/${path}`}`;
}

function unwrapEnvelope(status, body) {
  if (body && typeof body === 'object' && 'success' in body) {
    if (body.success) return body.data;
    throw aiErrorFromResponse(status === 200 ? 400 : status, body);
  }
  if (status >= 400) throw aiErrorFromResponse(status, body);
  return body;
}

/**
 * Parse a Server-Sent Events stream into event objects.
 * Accepts a web ReadableStream (response.body), an async iterable of
 * string/Uint8Array chunks, or a plain string. Yields parsed JSON payloads
 * (objects); a `data: [DONE]` line ends the stream. Comment lines and
 * `event:`/`id:`/`retry:` fields are handled per the SSE spec.
 */
export async function* parseSSEStream(source) {
  let buffer = '';
  const decoder = typeof TextDecoder !== 'undefined' ? new TextDecoder() : null;

  async function* chunks() {
    if (typeof source === 'string') {
      yield source;
      return;
    }
    if (source && typeof source.getReader === 'function') {
      const reader = source.getReader();
      try {
        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          if (value !== undefined) yield value;
        }
      } finally {
        reader.releaseLock?.();
      }
      return;
    }
    if (source && typeof source[Symbol.asyncIterator] === 'function') {
      yield* source;
      return;
    }
    throw new SpanstackAIError('parseSSEStream expects a ReadableStream, async iterable, or string');
  }

  function* drain(final) {
    for (;;) {
      const match = /\r\n\r\n|\n\n|\r\r/.exec(buffer);
      if (!match) break;
      const block = buffer.slice(0, match.index);
      buffer = buffer.slice(match.index + match[0].length);
      const event = parseSSEBlock(block);
      if (event !== undefined) yield event;
    }
    if (final && buffer.trim()) {
      const event = parseSSEBlock(buffer);
      buffer = '';
      if (event !== undefined) yield event;
    }
  }

  for await (const chunk of chunks()) {
    buffer +=
      typeof chunk === 'string' ? chunk : decoder ? decoder.decode(chunk, { stream: true }) : String(chunk);
    yield* drain(false);
  }
  if (decoder) buffer += decoder.decode();
  yield* drain(true);
}

function parseSSEBlock(block) {
  const dataLines = [];
  for (const rawLine of block.split(/\r\n|\n|\r/)) {
    const line = rawLine;
    if (!line || line.startsWith(':')) continue; // blank / comment (heartbeat)
    const colon = line.indexOf(':');
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? '' : line.slice(colon + 1);
    if (value.startsWith(' ')) value = value.slice(1);
    if (field === 'data') dataLines.push(value);
    // event/id/retry are accepted and ignored: payloads are self-describing.
  }
  if (!dataLines.length) return undefined;
  const text = dataLines.join('\n');
  if (text === '[DONE]') return { done: true };
  try {
    return JSON.parse(text);
  } catch {
    return { delta: text };
  }
}

/** Collect a stream() async iterator into { text, chunks, usage }. */
export async function collectStream(stream) {
  let text = '';
  let usage = null;
  const chunks = [];
  for await (const chunk of stream) {
    chunks.push(chunk);
    if (chunk?.delta) text += chunk.delta;
    if (chunk?.usage) usage = chunk.usage;
  }
  return { text, chunks, usage };
}

/**
 * createAIClient({
 *   baseUrl?, fetch?, token? (string | () => string|Promise<string>),
 *   headers?, timeout? (ms, default 30000, 0 disables),
 *   endpoints? (partial override of the /api/ai/* paths)
 * })
 */
export function createAIClient(options = {}) {
  const baseUrl = options.baseUrl ?? '';
  const fetchImpl = options.fetch ?? globalThis.fetch;
  if (typeof fetchImpl !== 'function') {
    throw new Error('No fetch implementation available; pass { fetch } to createAIClient.');
  }
  const endpoints = { ...DEFAULT_ENDPOINTS, ...(options.endpoints ?? {}) };
  const defaultHeaders = { ...(options.headers ?? {}) };
  const defaultTimeout = options.timeout ?? 30000;

  async function authHeaders(extra = {}) {
    const headers = { ...defaultHeaders, ...extra };
    let token = options.token;
    if (typeof token === 'function') token = await token();
    if (token && !headers.Authorization && !headers.authorization) {
      headers.Authorization = `Bearer ${token}`;
    }
    return headers;
  }

  async function rawFetch(method, path, body, callOptions = {}) {
    const timeout = callOptions.timeout ?? defaultTimeout;
    const headers = await authHeaders({
      ...(body !== undefined ? { 'content-type': 'application/json' } : {}),
      ...(callOptions.headers ?? {}),
    });
    const init = { method, headers };
    if (body !== undefined) init.body = JSON.stringify(body);
    let timer = null;
    let controller = null;
    if (timeout > 0 && typeof AbortController !== 'undefined' && !callOptions.signal) {
      controller = new AbortController();
      init.signal = controller.signal;
      timer = setTimeout(() => controller.abort(), timeout);
    } else if (callOptions.signal) {
      init.signal = callOptions.signal;
    }
    try {
      return await fetchImpl(joinUrl(baseUrl, path), init);
    } catch (error) {
      if (controller?.signal.aborted || error?.name === 'AbortError') {
        throw new AITimeoutError(`AI request timed out after ${timeout}ms`, {
          timeout,
          cause: error,
        });
      }
      throw new AINetworkError(error?.message || 'AI request failed (network error)', {
        cause: error,
      });
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  async function requestJson(method, path, body, callOptions) {
    const response = await rawFetch(method, path, body, callOptions);
    const text = typeof response.text === 'function' ? await response.text() : '';
    let parsed = null;
    if (text) {
      try {
        parsed = JSON.parse(text);
      } catch {
        parsed = { message: text };
      }
    }
    return unwrapEnvelope(response.status, parsed);
  }

  function chatBody(message, callOptions = {}) {
    if (Array.isArray(message)) {
      return { messages: message, ...pickDefined(callOptions, ['model']) };
    }
    if (message && typeof message === 'object') {
      return { ...message, ...pickDefined(callOptions, ['system', 'model']) };
    }
    return {
      message: String(message ?? ''),
      ...pickDefined(callOptions, ['system', 'model']),
    };
  }

  const client = {
    baseUrl,
    endpoints,

    /** chat('Hello', { system?, model? }) -> { text, provider, model, usage } */
    chat(message, callOptions = {}) {
      return requestJson('POST', endpoints.chat, chatBody(message, callOptions), callOptions);
    },

    /**
     * stream('Hello') -> async iterator of { delta, done?, usage?, provider?, model? }.
     * The final chunk has done: true and carries usage when the server sends it.
     */
    async *stream(message, callOptions = {}) {
      const response = await rawFetch(
        'POST',
        endpoints.stream,
        chatBody(message, callOptions),
        callOptions,
      );
      const ok = response.ok ?? (response.status >= 200 && response.status < 300);
      if (!ok) {
        const text = typeof response.text === 'function' ? await response.text() : '';
        let parsed = null;
        try {
          parsed = text ? JSON.parse(text) : null;
        } catch {
          parsed = { message: text };
        }
        throw aiErrorFromResponse(response.status, parsed);
      }
      const source =
        response.body ??
        (typeof response.text === 'function' ? await response.text() : '');
      yield* parseSSEStream(source);
    },

    /** ragAsk('What is Spanstack?', { namespace?, topK? }) -> { text, sources, citations } */
    ragAsk(question, callOptions = {}) {
      const body =
        question && typeof question === 'object'
          ? { ...question }
          : { question: String(question ?? '') };
      if (callOptions.namespace !== undefined) body.namespace = callOptions.namespace;
      const topK = callOptions.topK ?? callOptions.top_k;
      if (topK !== undefined) body.top_k = topK;
      return requestJson('POST', endpoints.ragAsk, body, callOptions);
    },

    /** agentRun('what is 2*(3+4)?', { maxSteps? }) -> { text, steps, stopped_reason, usage } */
    agentRun(task, callOptions = {}) {
      const body =
        task && typeof task === 'object' ? { ...task } : { task: String(task ?? '') };
      const maxSteps = callOptions.maxSteps ?? callOptions.max_steps;
      if (maxSteps !== undefined) body.max_steps = maxSteps;
      return requestJson('POST', endpoints.agentRun, body, callOptions);
    },

    /** usage() -> backend usage totals (tokens, cost, by provider/model/kind). */
    usage(callOptions = {}) {
      return requestJson('GET', endpoints.usage, undefined, callOptions);
    },
  };

  return client;
}

function pickDefined(source, keys) {
  const out = {};
  for (const key of keys) {
    if (source?.[key] !== undefined) out[key] = source[key];
  }
  return out;
}

export default createAIClient;
