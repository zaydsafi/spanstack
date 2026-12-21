import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  ValidationError,
  createForm,
  createMutation,
  createQueryCache,
  createWebSocket,
  mapValidationErrors,
  resolveWebSocketUrl,
} from '../client/src/index.js';

test('query cache: dedupe, staleTime freshness, invalidation', async () => {
  let now = 1000;
  const cache = createQueryCache({ now: () => now });
  let fetches = 0;
  const fetcher = async () => ({ n: ++fetches });

  const [a, b] = await Promise.all([
    cache.fetchQuery(['notes'], fetcher),
    cache.fetchQuery(['notes'], fetcher),
  ]);
  assert.deepEqual(a, { n: 1 });
  assert.deepEqual(b, { n: 1 });
  assert.equal(fetches, 1);

  // Fresh within staleTime: no refetch.
  now += 500;
  assert.deepEqual(await cache.fetchQuery(['notes'], fetcher, { staleTime: 1000 }), { n: 1 });
  // Stale after staleTime: refetch.
  now += 1000;
  assert.deepEqual(await cache.fetchQuery(['notes'], fetcher, { staleTime: 1000 }), { n: 2 });

  // Invalidation forces refetch even when fresh, and notifies subscribers.
  const seen = [];
  cache.subscribe(['notes'], (entry) => seen.push(entry.isStale));
  assert.equal(cache.invalidateQueries(['notes']), 1);
  assert.deepEqual(await cache.fetchQuery(['notes'], fetcher, { staleTime: 99999 }), { n: 3 });
  assert.ok(seen.includes(true));

  // Prefix invalidation matches array keys.
  cache.setQueryData(['notes', 1], { id: 1 });
  cache.setQueryData(['profile'], { id: 9 });
  assert.equal(cache.invalidateQueries(['notes']), 2);
  assert.equal(cache.getEntry(['profile']).isStale, false);
  assert.deepEqual(cache.getQueryData(['notes', 1]), { id: 1 });
});

test('query cache: errors recorded, setQueryData updater', async () => {
  const cache = createQueryCache();
  await assert.rejects(
    cache.fetchQuery('boom', async () => { throw new Error('nope'); }),
    /nope/,
  );
  assert.equal(cache.getEntry('boom').status, 'error');
  cache.setQueryData('count', 1);
  cache.setQueryData('count', (old) => old + 1);
  assert.equal(cache.getQueryData('count'), 2);
});

test('mutation core: lifecycle, invalidation, error path', async () => {
  const cache = createQueryCache();
  cache.setQueryData(['notes'], []);
  const states = [];
  const mutation = createMutation({
    mutationFn: async (title) => ({ id: 1, title }),
    queryCache: cache,
    invalidate: ['notes'],
  });
  mutation.subscribe((s) => states.push(s.status));
  const data = await mutation.mutate('Hi');
  assert.deepEqual(data, { id: 1, title: 'Hi' });
  assert.deepEqual(states, ['pending', 'success']);
  assert.equal(cache.getEntry(['notes']).isStale, true);

  const failing = createMutation({
    mutationFn: async () => { throw new Error('bad'); },
  });
  await assert.rejects(failing.mutate(), /bad/);
  assert.equal(failing.getState().status, 'error');
  failing.reset();
  assert.equal(failing.getState().status, 'idle');
});

test('form helper: change events, validation, 422 mapping', async () => {
  const form = createForm({
    initialValues: { email: '', password: '' },
    validate: (values) => (values.email.includes('@') ? {} : { email: 'Invalid email' }),
    onSubmit: async () => {
      throw new ValidationError('Validation failed', {
        fields: { email: ['Already taken'], password: ['Too short', 'Needs a digit'] },
      });
    },
  });
  form.handleChange({ target: { name: 'email', value: 'not-an-email' } });
  assert.equal(await form.submit(), undefined);
  assert.equal(form.errors.email, 'Invalid email');

  form.handleChange('email', 'ada@example.com');
  assert.equal(form.errors.email, undefined); // cleared on change
  form.handleChange('password', 'x');
  await form.submit();
  assert.equal(form.submitting, false);
  assert.deepEqual(form.errors, { email: 'Already taken', password: 'Too short' });
  assert.deepEqual(mapValidationErrors(new Error('other')), {});

  form.reset();
  assert.deepEqual(form.values, { email: '', password: '' });
});

test('form helper: success path and submitError', async () => {
  const okForm = createForm({
    initialValues: { title: 'Hi' },
    onSubmit: async (values) => ({ saved: values.title }),
  });
  assert.deepEqual(await okForm.submit({ preventDefault() {} }), { saved: 'Hi' });

  const badForm = createForm({
    initialValues: {},
    onSubmit: async () => { throw new Error('server down'); },
  });
  await badForm.submit();
  assert.equal(badForm.submitError.message, 'server down');
});

class FakeWebSocket {
  static instances = [];
  constructor(url, protocols) {
    this.url = url;
    this.protocols = protocols;
    this.readyState = 0;
    this.sent = [];
    FakeWebSocket.instances.push(this);
  }
  send(data) { this.sent.push(data); }
  close() { this.readyState = 3; this.onclose?.({ code: 1000 }); }
  open() { this.readyState = 1; this.onopen?.({}); }
  message(data) { this.onmessage?.({ data }); }
  drop() { this.readyState = 3; this.onclose?.({ code: 1006 }); }
}

test('websocket wrapper: queue, sendJson, JSON parse, reconnect backoff', () => {
  FakeWebSocket.instances = [];
  const timers = [];
  const received = [];
  const ws = createWebSocket('ws://api.test/ws', {
    WebSocketImpl: FakeWebSocket,
    baseDelay: 100,
    setTimeoutImpl: (fn, ms) => { timers.push({ fn, ms }); return timers.length; },
    clearTimeoutImpl: () => {},
    onMessage: (data) => received.push(data),
  });
  const first = FakeWebSocket.instances[0];
  ws.sendJson({ hello: 'world' }); // queued while connecting
  first.open();
  assert.deepEqual(first.sent, ['{"hello":"world"}']);
  ws.send('ping');
  assert.deepEqual(first.sent, ['{"hello":"world"}', 'ping']);
  first.message('{"echo":"ping"}');
  first.message('plain text');
  assert.deepEqual(received, [{ echo: 'ping' }, 'plain text']);

  first.drop(); // unexpected close -> reconnect scheduled with backoff
  assert.equal(timers.length, 1);
  assert.equal(timers[0].ms, 100);
  timers[0].fn();
  assert.equal(FakeWebSocket.instances.length, 2);
  FakeWebSocket.instances[1].open();
  assert.equal(ws.reconnectAttempts, 0);

  ws.close(); // manual close: no reconnect
  assert.equal(timers.length, 1);
});

test('resolveWebSocketUrl maps http base and relative paths', () => {
  assert.equal(resolveWebSocketUrl('http://localhost:8000', '/ws'), 'ws://localhost:8000/ws');
  assert.equal(resolveWebSocketUrl('https://api.test/', 'ws'), 'wss://api.test/ws');
  assert.equal(resolveWebSocketUrl('', 'ws://other.test/ws'), 'ws://other.test/ws');
});
