// @spanstack/realtime tests: mock WebSocket/EventSource + fake timers.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createRealtimeClient } from '../realtime/index.js';

class MockWebSocket {
  static instances = [];

  constructor(url) {
    this.url = url;
    this.sent = [];
    this.readyState = 0;
    MockWebSocket.instances.push(this);
  }

  send(data) {
    this.sent.push(JSON.parse(data));
  }

  close() {
    this.readyState = 3;
    this.onclose?.({ code: 1000 });
  }

  // Server-side simulation helpers.
  open() {
    this.readyState = 1;
    this.onopen?.();
  }

  receive(frame) {
    this.onmessage?.({ data: JSON.stringify(frame) });
  }

  drop() {
    this.readyState = 3;
    this.onclose?.({ code: 1006 });
  }
}

class MockEventSource {
  static instances = [];

  constructor(url) {
    this.url = url;
    this.readyState = 0;
    this.closed = false;
    MockEventSource.instances.push(this);
  }

  close() {
    this.closed = true;
    this.readyState = 2;
  }

  open() {
    this.readyState = 1;
    this.onopen?.();
  }

  receive(frame) {
    this.onmessage?.({ data: JSON.stringify(frame) });
  }

  fail(readyState) {
    this.readyState = readyState;
    this.onerror?.(new Error('sse error'));
  }
}

function fakeTimers() {
  const timeouts = [];
  const intervals = [];
  return {
    timeouts,
    intervals,
    setTimeoutImpl: (fn, delay) => {
      const timer = { fn, delay, cleared: false };
      timeouts.push(timer);
      return timer;
    },
    clearTimeoutImpl: (timer) => {
      timer.cleared = true;
    },
    setIntervalImpl: (fn, delay) => {
      const timer = { fn, delay, cleared: false };
      intervals.push(timer);
      return timer;
    },
    clearIntervalImpl: (timer) => {
      timer.cleared = true;
    },
    runNextTimeout() {
      const timer = timeouts.shift();
      assert.ok(timer, 'expected a scheduled timeout');
      if (!timer.cleared) timer.fn();
      return timer;
    },
  };
}

function wsClient(options = {}) {
  MockWebSocket.instances = [];
  const timers = fakeTimers();
  const client = createRealtimeClient({
    url: 'ws://api.test/ws/realtime',
    WebSocketImpl: MockWebSocket,
    heartbeatMs: 0,
    ...timers,
    ...options,
  });
  return { client, timers, socket: () => MockWebSocket.instances.at(-1) };
}

test('subscribe sends frame on open and dispatches bound events', () => {
  const { client, socket } = wsClient({ token: 'tok-1' });
  const seen = [];
  const channel = client.subscribe('news');
  channel.bind('headline', (data) => seen.push(data));
  assert.equal(client.state, 'connecting');
  assert.equal(socket().url, 'ws://api.test/ws/realtime?token=tok-1');
  socket().open();
  assert.equal(client.state, 'open');
  assert.deepEqual(socket().sent, [{ type: 'subscribe', channel: 'news' }]);
  socket().receive({ type: 'subscribed', channel: 'news' });
  assert.equal(channel.subscribed, true);
  socket().receive({ type: 'event', channel: 'news', event: 'headline', data: { t: 1 } });
  socket().receive({ type: 'event', channel: 'news', event: 'other', data: { t: 2 } });
  assert.deepEqual(seen, [{ t: 1 }]);
  client.disconnect();
});

test('presence roster callbacks track join/leave', () => {
  const { client, socket } = wsClient();
  const calls = [];
  const room = client.subscribe('presence-room', {
    onMembers: (members) => calls.push(['members', members.map((m) => m.id)]),
    onMemberAdded: (member) => calls.push(['added', member.id]),
    onMemberRemoved: (member) => calls.push(['removed', member.id]),
  });
  socket().open();
  socket().receive({
    type: 'subscribed',
    channel: 'presence-room',
    members: [{ id: 1, name: 'Ada' }],
  });
  socket().receive({
    type: 'event',
    channel: 'presence-room',
    event: 'presence:member_added',
    data: { member: { id: 2, name: 'Grace' } },
  });
  assert.deepEqual(room.members.map((m) => m.id), [1, 2]);
  socket().receive({
    type: 'event',
    channel: 'presence-room',
    event: 'presence:member_removed',
    data: { member: { id: 1, name: 'Ada' } },
  });
  assert.deepEqual(room.members.map((m) => m.id), [2]);
  assert.deepEqual(calls, [['members', [1]], ['added', 2], ['removed', 1]]);
  client.disconnect();
});

test('reconnect backs off exponentially and resubscribes', () => {
  const { client, socket, timers } = wsClient({ baseDelay: 100, maxDelay: 250 });
  client.subscribe('news');
  client.subscribe('private-user.7');
  socket().open();
  socket().drop();
  assert.equal(client.state, 'reconnecting');
  assert.equal(timers.timeouts[0].delay, 100);
  timers.runNextTimeout(); // reconnect attempt 1
  socket().drop(); // fails before open
  assert.equal(timers.timeouts[0].delay, 200);
  timers.runNextTimeout();
  socket().drop();
  assert.equal(timers.timeouts[0].delay, 250); // capped at maxDelay
  timers.runNextTimeout();
  socket().open();
  assert.equal(client.state, 'open');
  assert.equal(client.reconnectAttempts, 0);
  assert.deepEqual(socket().sent, [
    { type: 'subscribe', channel: 'news' },
    { type: 'subscribe', channel: 'private-user.7' },
  ]);
  client.disconnect();
});

test('manual disconnect never reconnects; maxRetries gives up', () => {
  const { client, socket, timers } = wsClient();
  client.subscribe('news');
  socket().open();
  client.disconnect();
  assert.equal(client.state, 'closed');
  assert.equal(timers.timeouts.length, 0);

  const limited = wsClient({ maxRetries: 1, baseDelay: 10 });
  limited.client.subscribe('news');
  limited.socket().open();
  limited.socket().drop();
  limited.timers.runNextTimeout();
  limited.socket().drop(); // second failure exceeds maxRetries
  assert.equal(limited.client.state, 'closed');
});

test('unsubscribe, publish, wildcard bind and unbind', () => {
  const { client, socket } = wsClient();
  const room = client.subscribe('news');
  socket().open();
  const seen = [];
  const unbind = room.bind('*', (data, frame) => seen.push(frame.event));
  socket().receive({ type: 'event', channel: 'news', event: 'a', data: 1 });
  unbind();
  socket().receive({ type: 'event', channel: 'news', event: 'b', data: 2 });
  assert.deepEqual(seen, ['a']);
  room.publish('chat', { text: 'hi' });
  assert.deepEqual(socket().sent.at(-1), {
    type: 'publish',
    channel: 'news',
    event: 'chat',
    data: { text: 'hi' },
  });
  room.unsubscribe();
  assert.deepEqual(socket().sent.at(-1), { type: 'unsubscribe', channel: 'news' });
  assert.equal(client.channel('news'), null);
  client.disconnect();
});

test('heartbeat pings on interval; errors routed to channel/client', () => {
  const errors = [];
  const { client, socket, timers } = wsClient({
    heartbeatMs: 1000,
    onError: (error) => errors.push(error),
  });
  const channelErrors = [];
  client.subscribe('private-x', { onError: (frame) => channelErrors.push(frame) });
  socket().open();
  assert.equal(timers.intervals[0].delay, 1000);
  timers.intervals[0].fn();
  assert.deepEqual(socket().sent.at(-1), { type: 'ping' });
  socket().receive({ type: 'error', channel: 'private-x', error: 'denied' });
  socket().receive({ type: 'error', error: 'global' });
  assert.equal(channelErrors[0].error, 'denied');
  assert.equal(errors[0].error, 'global');
  client.disconnect();
  assert.equal(timers.intervals[0].cleared, true);
});

test('sse transport: channel params, events, restart on subscribe change', () => {
  MockEventSource.instances = [];
  const timers = fakeTimers();
  const client = createRealtimeClient({
    url: 'http://api.test/realtime/events',
    transport: 'sse',
    token: 'tok-2',
    EventSourceImpl: MockEventSource,
    ...timers,
  });
  const seen = [];
  client.subscribe('news').bind('headline', (data) => seen.push(data));
  let source = MockEventSource.instances.at(-1);
  assert.equal(source.url, 'http://api.test/realtime/events?token=tok-2&channel=news');
  source.open();
  source.receive({ type: 'event', channel: 'news', event: 'headline', data: { t: 1 } });
  assert.deepEqual(seen, [{ t: 1 }]);
  assert.throws(() => client.channel('news').publish('x', {}), /receive-only/);

  client.subscribe('sports'); // channel set changed -> new EventSource
  assert.equal(source.closed, true);
  source = MockEventSource.instances.at(-1);
  assert.ok(source.url.includes('channel=news&channel=sports'));
  source.open();
  assert.equal(client.state, 'open');
  client.disconnect();
  assert.equal(source.closed, true);
});

test('sse reconnects with backoff only after EventSource gives up', () => {
  MockEventSource.instances = [];
  const timers = fakeTimers();
  const client = createRealtimeClient({
    url: 'http://api.test/realtime/events',
    transport: 'sse',
    EventSourceImpl: MockEventSource,
    baseDelay: 50,
    ...timers,
  });
  client.subscribe('news');
  const source = MockEventSource.instances.at(-1);
  source.open();
  source.fail(0); // CONNECTING: native retry, no takeover
  assert.equal(timers.timeouts.length, 0);
  assert.equal(client.state, 'open');
  source.fail(2); // CLOSED: our backoff reconnect
  assert.equal(client.state, 'reconnecting');
  assert.equal(timers.timeouts[0].delay, 50);
  timers.runNextTimeout();
  assert.equal(MockEventSource.instances.length, 2);
  client.disconnect();
});

test('requires url and a transport implementation', () => {
  assert.throws(() => createRealtimeClient({}), /requires \{ url \}/);
  assert.throws(
    () => createRealtimeClient({ url: 'ws://x', transport: 'carrier-pigeon' }),
    /unknown transport/,
  );
});
