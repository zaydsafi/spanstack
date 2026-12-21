import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  AuthError,
  NetworkError,
  SpanstackError,
  TimeoutError,
  ValidationError,
  cookieTokenStore,
  createClient,
  localStorageTokenStore,
  memoryTokenStore,
} from '../client/src/index.js';
import { err, mockFetch, noSleep, ok } from './helpers.js';

test('client unwraps success envelope and joins baseUrl', async () => {
  const fetch = mockFetch(() => ok({ notes: [1, 2] }));
  const client = createClient({ baseUrl: 'http://api.test/', fetch });
  const data = await client.get('/api/notes');
  assert.deepEqual(data, { notes: [1, 2] });
  assert.equal(fetch.calls[0].url, 'http://api.test/api/notes');
  assert.equal(fetch.calls[0].init.method, 'GET');
});

test('raw option returns status/headers/body; non-envelope passes through', async () => {
  const fetch = mockFetch((url) =>
    url.endsWith('/raw') ? ok({ a: 1 }) : { ...ok(null), text: async () => '{"plain":true}' },
  );
  const client = createClient({ baseUrl: 'http://api.test', fetch });
  const raw = await client.get('/raw', { raw: true });
  assert.equal(raw.status, 200);
  assert.deepEqual(raw.body, { success: true, data: { a: 1 } });
  assert.deepEqual(await client.get('/plain'), { plain: true });
});

test('query params, headers and Bearer injection', async () => {
  const store = memoryTokenStore({ accessToken: 'tok123' });
  const fetch = mockFetch(() => ok({}));
  const client = createClient({
    baseUrl: 'http://api.test',
    fetch,
    tokenStore: store,
    headers: { 'X-App': 'demo' },
  });
  await client.get('/api/notes', { query: { page: 2, tag: ['a', 'b'], skip: null } });
  const { url, init } = fetch.calls[0];
  assert.equal(url, 'http://api.test/api/notes?page=2&tag=a&tag=b');
  assert.equal(init.headers.Authorization, 'Bearer tok123');
  assert.equal(init.headers['X-App'], 'demo');
  await client.post('/api/auth/login', { email: 'a@b.c' }, { auth: false });
  assert.equal(fetch.calls[1].init.headers.Authorization, undefined);
  assert.equal(fetch.calls[1].init.headers['Content-Type'], 'application/json');
  assert.deepEqual(JSON.parse(fetch.calls[1].init.body), { email: 'a@b.c' });
});

test('422 throws ValidationError with fields', async () => {
  const fetch = mockFetch(() =>
    err(422, 'Validation failed', { errors: { email: ['Invalid email'], password: ['Too short'] } }),
  );
  const client = createClient({ fetch, retry: false });
  await assert.rejects(client.post('/api/auth/register', {}), (error) => {
    assert.ok(error instanceof ValidationError);
    assert.equal(error.status, 422);
    assert.deepEqual(error.fields, { email: ['Invalid email'], password: ['Too short'] });
    assert.deepEqual(error.errors, error.fields);
    return true;
  });
});

test('401 without refresh token throws AuthError; 500 throws SpanstackError', async () => {
  const fetch = mockFetch((url) => (url.includes('me') ? err(401, 'Unauthorized') : err(500, 'Boom')));
  const client = createClient({ fetch, retry: false });
  await assert.rejects(client.get('/api/auth/me'), AuthError);
  await assert.rejects(client.get('/x'), (e) => e instanceof SpanstackError && e.status === 500);
});

test('refresh-on-401 is single-flight for concurrent requests', async () => {
  let refreshCalls = 0;
  const store = memoryTokenStore({ accessToken: 'old', refreshToken: 'r1' });
  const fetch = mockFetch((url, init) => {
    if (url.endsWith('/api/auth/refresh')) {
      refreshCalls += 1;
      return ok({ access_token: 'new', refresh_token: 'r2', token_type: 'bearer', expires_in: 900 });
    }
    return init.headers.Authorization === 'Bearer new' ? ok({ secret: true }) : err(401, 'expired');
  });
  const client = createClient({ baseUrl: 'http://api.test', fetch, tokenStore: store, retry: false });
  const [a, b, c] = await Promise.all([
    client.get('/api/profile'),
    client.get('/api/notes'),
    client.get('/api/auth/me'),
  ]);
  assert.deepEqual([a, b, c], [{ secret: true }, { secret: true }, { secret: true }]);
  assert.equal(refreshCalls, 1);
  assert.equal(store.getAccessToken(), 'new');
  assert.equal(store.getRefreshToken(), 'r2');
});

test('refresh failure clears tokens, fires onAuthFailure, throws original 401', async () => {
  const store = memoryTokenStore({ accessToken: 'old', refreshToken: 'bad' });
  let failures = 0;
  const fetch = mockFetch((url) =>
    url.endsWith('/api/auth/refresh') ? err(401, 'refresh expired') : err(401, 'expired'),
  );
  const client = createClient({
    baseUrl: 'http://api.test',
    fetch,
    tokenStore: store,
    retry: false,
    onAuthFailure: () => { failures += 1; },
  });
  await assert.rejects(client.get('/api/profile'), (e) => e instanceof AuthError && e.message === 'expired');
  assert.equal(failures, 1);
  assert.equal(store.getAccessToken(), null);
  assert.equal(store.getRefreshToken(), null);
});

test('custom refresh handler is used when provided', async () => {
  const store = memoryTokenStore({ accessToken: 'old', refreshToken: 'r1' });
  const fetch = mockFetch((url, init) =>
    init.headers.Authorization === 'Bearer fresh' ? ok({ ok: 1 }) : err(401, 'expired'),
  );
  const client = createClient({
    fetch,
    tokenStore: store,
    retry: false,
    refresh: async (refreshToken) => {
      assert.equal(refreshToken, 'r1');
      return { access_token: 'fresh', refresh_token: 'r2' };
    },
  });
  assert.deepEqual(await client.get('/x'), { ok: 1 });
  assert.equal(store.getRefreshToken(), 'r2');
});

test('retries idempotent GET on 5xx with backoff, then succeeds', async () => {
  const delays = [];
  let attempts = 0;
  const fetch = mockFetch(() => (++attempts < 3 ? err(503, 'down') : ok({ up: true })));
  const client = createClient({
    fetch,
    retry: { retries: 3, baseDelay: 100, maxDelay: 1000 },
    sleep: async (ms) => { delays.push(ms); },
    random: () => 0,
  });
  assert.deepEqual(await client.get('/x'), { up: true });
  assert.equal(attempts, 3);
  assert.deepEqual(delays, [100, 200]);
});

test('does not retry POST on 5xx or GET on 4xx', async () => {
  let postAttempts = 0;
  let getAttempts = 0;
  const fetch = mockFetch((url) => {
    if (url.endsWith('/make')) { postAttempts += 1; return err(500, 'boom'); }
    getAttempts += 1; return err(404, 'nope');
  });
  const client = createClient({ fetch, retry: { retries: 3 }, sleep: noSleep });
  await assert.rejects(client.post('/make', {}), SpanstackError);
  await assert.rejects(client.get('/missing'), SpanstackError);
  assert.equal(postAttempts, 1);
  assert.equal(getAttempts, 1);
});

test('retries network errors for idempotent methods; NetworkError otherwise', async () => {
  let attempts = 0;
  const fetch = mockFetch(() => {
    attempts += 1;
    if (attempts < 2) throw new TypeError('fetch failed');
    return ok({ ok: true });
  });
  const client = createClient({ fetch, retry: { retries: 2 }, sleep: noSleep });
  assert.deepEqual(await client.get('/x'), { ok: true });

  const failing = createClient({
    fetch: mockFetch(() => { throw new TypeError('offline'); }),
    retry: false,
  });
  await assert.rejects(failing.post('/x', {}), NetworkError);
});

test('timeout aborts and throws TimeoutError', async () => {
  const fetch = (url, init) =>
    new Promise((_resolve, reject) => {
      init.signal.addEventListener('abort', () => {
        const e = new Error('aborted');
        e.name = 'AbortError';
        reject(e);
      });
    });
  const client = createClient({ fetch, timeout: 10, retry: false });
  await assert.rejects(client.get('/slow'), (e) => e instanceof TimeoutError && e.timeout === 10);
});

test('caller AbortSignal aborts with AbortError', async () => {
  const fetch = (url, init) =>
    new Promise((_resolve, reject) => {
      init.signal.addEventListener('abort', () => {
        const e = new Error('aborted');
        e.name = 'AbortError';
        reject(e);
      });
    });
  const client = createClient({ fetch, timeout: 0, retry: false });
  const controller = new AbortController();
  const promise = client.get('/slow', { signal: controller.signal });
  controller.abort();
  await assert.rejects(promise, (e) => e.name === 'AbortError');
});

test('upload sends FormData with file and fields via fetch', async () => {
  const fetch = mockFetch(() => ok({ stored: true }));
  const client = createClient({ baseUrl: 'http://api.test', fetch, retry: false });
  const file = new Blob(['hello'], { type: 'text/plain' });
  const data = await client.upload('/api/files', file, {
    fields: { title: 'Greeting', tag: ['a', 'b'] },
    filename: 'hello.txt',
  });
  assert.deepEqual(data, { stored: true });
  const body = fetch.calls[0].init.body;
  assert.ok(body instanceof FormData);
  assert.equal(body.get('title'), 'Greeting');
  assert.deepEqual(body.getAll('tag'), ['a', 'b']);
  assert.equal(body.get('file').name, 'hello.txt');
});

test('upload uses XHR path with onProgress when available', async () => {
  class FakeXHR {
    constructor() { this.upload = {}; this.headers = {}; }
    open(method, url) { this.method = method; this.url = url; }
    setRequestHeader(k, v) { this.headers[k] = v; }
    send() {
      this.upload.onprogress({ loaded: 5, total: 10, lengthComputable: true });
      this.status = 201;
      this.responseText = JSON.stringify({ success: true, data: { id: 7 } });
      this.onload();
    }
  }
  const client = createClient({
    baseUrl: 'http://api.test',
    fetch: mockFetch(() => { throw new Error('fetch must not be used'); }),
    tokenStore: memoryTokenStore({ accessToken: 'tok' }),
    XMLHttpRequestImpl: FakeXHR,
  });
  const progress = [];
  const data = await client.upload('/api/files', new Blob(['x']), {
    onProgress: (p) => progress.push(p),
  });
  assert.deepEqual(data, { id: 7 });
  assert.deepEqual(progress, [{ loaded: 5, total: 10, lengthComputable: true, percent: 0.5 }]);
});

test('token stores: memory aliases, localStorage fallback, cookie round-trip', () => {
  const memory = memoryTokenStore();
  memory.set({ accessToken: 'a', refreshToken: 'r' });
  assert.deepEqual(memory.get(), { accessToken: 'a', refreshToken: 'r' });
  memory.clear();
  assert.equal(memory.getAccessToken(), null);

  // No localStorage in Node: falls back to memory, still functional.
  const fallback = localStorageTokenStore();
  fallback.setTokens({ accessToken: 'x' });
  assert.equal(fallback.getAccessToken(), 'x');

  const backing = new Map();
  const storage = {
    getItem: (k) => backing.get(k) ?? null,
    setItem: (k, v) => backing.set(k, v),
    removeItem: (k) => backing.delete(k),
  };
  const stored = localStorageTokenStore({ storage });
  stored.setTokens({ accessToken: 'a2', refreshToken: 'r2' });
  assert.equal(backing.get('spanstack:access_token'), 'a2');
  stored.clear();
  assert.equal(stored.getRefreshToken(), null);

  const doc = { cookie: '' };
  const cookies = cookieTokenStore({ document: doc });
  cookies.setTokens({ accessToken: 'ca' });
  assert.match(doc.cookie, /spanstack_access_token=ca/);
  doc.cookie = 'spanstack_access_token=ca; spanstack_refresh_token=cr';
  assert.equal(cookies.getAccessToken(), 'ca');
  assert.equal(cookies.getRefreshToken(), 'cr');
});
