// @spanstack/realtime — channel pub/sub client for spanstack-realtime.
//
//   import { createRealtimeClient } from '@spanstack/realtime';
//
//   const realtime = createRealtimeClient({ url: 'ws://localhost:8000/ws/realtime' });
//   const room = realtime.subscribe('presence-room1', {
//     onMembers: (members) => renderRoster(members),
//     onMemberAdded: (member) => addToRoster(member),
//     onMemberRemoved: (member) => removeFromRoster(member),
//   });
//   room.bind('chat.message', (data) => appendMessage(data));
//   realtime.subscribe('news').bind('headline', showHeadline);
//
// Transports: WebSocket (default, full protocol incl. client publish
// when the server allows it) or SSE via EventSource (receive-only;
// changing the channel set reconnects the EventSource). Both speak
// the same JSON frames as spanstack_realtime.asgi. Reconnect uses
// exponential backoff and resubscribes every channel automatically.
// Zero dependencies; WebSocket/EventSource implementations and timers
// are injectable for tests and non-browser runtimes.

const PRESENCE_EVENTS = {
  'presence:subscription_succeeded': 'members',
  'presence:member_added': 'added',
  'presence:member_removed': 'removed',
};

function appendParams(url, params) {
  const entries = Object.entries(params).filter(([, v]) => v !== undefined && v !== null);
  if (!entries.length) return url;
  const separator = url.includes('?') ? '&' : '?';
  const query = entries
    .flatMap(([key, value]) =>
      (Array.isArray(value) ? value : [value]).map(
        (item) => `${encodeURIComponent(key)}=${encodeURIComponent(item)}`,
      ),
    )
    .join('&');
  return `${url}${separator}${query}`;
}

class Channel {
  constructor(client, name, options = {}) {
    this.client = client;
    this.name = name;
    this.members = []; // presence roster (member info objects)
    this.subscribed = false;
    this._handlers = new Map(); // event -> Set<callback>
    this._presence = {
      onMembers: options.onMembers ?? null,
      onMemberAdded: options.onMemberAdded ?? null,
      onMemberRemoved: options.onMemberRemoved ?? null,
    };
    this._onSubscribed = options.onSubscribed ?? null;
    this._onError = options.onError ?? null;
  }

  /** Listen for a named event on this channel. Returns an unbind fn. */
  bind(event, callback) {
    if (!this._handlers.has(event)) this._handlers.set(event, new Set());
    this._handlers.get(event).add(callback);
    return () => this.unbind(event, callback);
  }

  unbind(event, callback) {
    if (event === undefined) {
      this._handlers.clear();
      return;
    }
    const set = this._handlers.get(event);
    if (!set) return;
    if (callback === undefined) set.clear();
    else set.delete(callback);
  }

  /** Presence callbacks: { onMembers, onMemberAdded, onMemberRemoved }. */
  onPresence(callbacks = {}) {
    Object.assign(this._presence, callbacks);
    return this;
  }

  /** Client-side publish (server must enable allow_client_events). */
  publish(event, data) {
    this.client._publish(this.name, event, data);
  }

  unsubscribe() {
    this.client.unsubscribe(this.name);
  }

  _handleSubscribed(frame) {
    this.subscribed = true;
    if (Array.isArray(frame.members)) {
      this.members = frame.members;
      this._presence.onMembers?.(this.members);
    }
    this._onSubscribed?.(frame);
  }

  _handleEvent(frame) {
    const presenceKind = PRESENCE_EVENTS[frame.event];
    if (presenceKind === 'members' && Array.isArray(frame.data?.members)) {
      this.members = frame.data.members;
      this._presence.onMembers?.(this.members);
    } else if (presenceKind === 'added' && frame.data?.member) {
      const member = frame.data.member;
      if (!this.members.some((m) => String(m.id) === String(member.id))) {
        this.members = [...this.members, member];
      }
      this._presence.onMemberAdded?.(member, this.members);
    } else if (presenceKind === 'removed' && frame.data?.member) {
      const member = frame.data.member;
      this.members = this.members.filter((m) => String(m.id) !== String(member.id));
      this._presence.onMemberRemoved?.(member, this.members);
    }
    const handlers = this._handlers.get(frame.event);
    if (handlers) {
      for (const callback of [...handlers]) callback(frame.data, frame);
    }
    const wildcard = this._handlers.get('*');
    if (wildcard) {
      for (const callback of [...wildcard]) callback(frame.data, frame);
    }
  }

  _handleError(frame) {
    this._onError?.(frame);
  }
}

/**
 * createRealtimeClient(options) -> client
 *
 * options: url (required), transport ('websocket' | 'sse'),
 * token (appended as ?token= for server-side user resolution),
 * WebSocketImpl, EventSourceImpl, reconnect (default true),
 * baseDelay (ms, default 500), maxDelay (default 30000),
 * maxRetries (default Infinity), heartbeatMs (WS ping interval,
 * default 30000, 0 disables), setTimeoutImpl/clearTimeoutImpl,
 * setIntervalImpl/clearIntervalImpl, onOpen, onClose, onError,
 * onStateChange(state).
 *
 * client: subscribe(channel, options?) -> Channel, unsubscribe(name),
 * channel(name), connect(), disconnect(), state, reconnectAttempts.
 * Connecting is lazy: the first subscribe (or connect()) opens the
 * transport. disconnect() is final until connect()/subscribe() again.
 */
export function createRealtimeClient(options = {}) {
  const {
    url,
    transport = 'websocket',
    token,
    reconnect = true,
    baseDelay = 500,
    maxDelay = 30000,
    maxRetries = Infinity,
    heartbeatMs = 30000,
  } = options;
  if (!url) throw new Error('createRealtimeClient requires { url }');
  if (transport !== 'websocket' && transport !== 'sse') {
    throw new Error(`unknown transport: ${transport}`);
  }
  const setTimeoutImpl = options.setTimeoutImpl ?? globalThis.setTimeout;
  const clearTimeoutImpl = options.clearTimeoutImpl ?? globalThis.clearTimeout;
  const setIntervalImpl = options.setIntervalImpl ?? globalThis.setInterval;
  const clearIntervalImpl = options.clearIntervalImpl ?? globalThis.clearInterval;

  const channels = new Map();
  let socket = null; // WebSocket or EventSource instance
  let manuallyClosed = false;
  let reconnectTimer = null;
  let heartbeatTimer = null;

  const client = {
    state: 'closed', // closed | connecting | open | reconnecting
    reconnectAttempts: 0,
    subscribe,
    unsubscribe,
    channel: (name) => channels.get(name) ?? null,
    connect,
    disconnect,
    _publish,
  };

  function setState(state) {
    client.state = state;
    options.onStateChange?.(state);
  }

  function subscribe(name, channelOptions = {}) {
    let channel = channels.get(name);
    if (!channel) {
      channel = new Channel(client, name, channelOptions);
      channels.set(name, channel);
      if (transport === 'sse') {
        // SSE channel set is fixed per connection: reconnect to add.
        if (socket) restartSse();
        else connect();
      } else if (client.state === 'open') {
        send({ type: 'subscribe', channel: name });
      } else {
        connect();
      }
    } else if (channelOptions && Object.keys(channelOptions).length) {
      channel.onPresence(channelOptions);
    }
    return channel;
  }

  function unsubscribe(name) {
    const channel = channels.get(name);
    if (!channel) return;
    channels.delete(name);
    channel.subscribed = false;
    if (transport === 'sse') {
      if (socket) restartSse();
    } else if (client.state === 'open') {
      send({ type: 'unsubscribe', channel: name });
    }
  }

  function connect() {
    manuallyClosed = false;
    if (socket || client.state === 'connecting') return;
    if (transport === 'sse') connectSse();
    else connectWebSocket();
  }

  function disconnect() {
    manuallyClosed = true;
    clearReconnect();
    stopHeartbeat();
    if (socket) {
      const current = socket;
      socket = null;
      current.close?.();
    }
    for (const channel of channels.values()) channel.subscribed = false;
    setState('closed');
  }

  function _publish(channel, event, data) {
    if (transport === 'sse') {
      throw new Error('SSE transport is receive-only; use WebSocket to publish');
    }
    if (client.state !== 'open') throw new Error('realtime client is not connected');
    send({ type: 'publish', channel, event, data });
  }

  function send(frame) {
    socket?.send(JSON.stringify(frame));
  }

  function handleFrame(frame) {
    if (!frame || typeof frame !== 'object') return;
    const channel = frame.channel ? channels.get(frame.channel) : null;
    if (frame.type === 'subscribed') channel?._handleSubscribed(frame);
    else if (frame.type === 'event') channel?._handleEvent(frame);
    else if (frame.type === 'error') {
      if (channel) channel._handleError(frame);
      else options.onError?.(frame);
    }
    // 'pong' and 'unsubscribed' need no action.
  }

  function scheduleReconnect() {
    if (manuallyClosed || !reconnect) {
      setState('closed');
      return;
    }
    if (client.reconnectAttempts >= maxRetries) {
      setState('closed');
      options.onError?.(new Error('realtime reconnect attempts exhausted'));
      return;
    }
    const delay = Math.min(maxDelay, baseDelay * 2 ** client.reconnectAttempts);
    client.reconnectAttempts += 1;
    setState('reconnecting');
    reconnectTimer = setTimeoutImpl(() => {
      reconnectTimer = null;
      if (!manuallyClosed) connect();
    }, delay);
    reconnectTimer?.unref?.();
  }

  function clearReconnect() {
    if (reconnectTimer !== null) clearTimeoutImpl(reconnectTimer);
    reconnectTimer = null;
  }

  function startHeartbeat() {
    stopHeartbeat();
    if (!heartbeatMs || transport !== 'websocket') return;
    heartbeatTimer = setIntervalImpl(() => {
      if (client.state === 'open') send({ type: 'ping' });
    }, heartbeatMs);
    heartbeatTimer?.unref?.();
  }

  function stopHeartbeat() {
    if (heartbeatTimer !== null) clearIntervalImpl(heartbeatTimer);
    heartbeatTimer = null;
  }

  function onTransportOpen() {
    client.reconnectAttempts = 0;
    setState('open');
    options.onOpen?.();
    if (transport === 'websocket') {
      for (const name of channels.keys()) send({ type: 'subscribe', channel: name });
      startHeartbeat();
    }
  }

  function onTransportClose(event) {
    socket = null;
    stopHeartbeat();
    for (const channel of channels.values()) channel.subscribed = false;
    options.onClose?.(event);
    scheduleReconnect();
  }

  function connectWebSocket() {
    const Impl = options.WebSocketImpl ?? globalThis.WebSocket;
    if (!Impl) {
      throw new Error(
        'No WebSocket implementation available; pass { WebSocketImpl } ' +
          '(browsers provide one natively).',
      );
    }
    setState(client.reconnectAttempts ? 'reconnecting' : 'connecting');
    const ws = new Impl(appendParams(url, { token }));
    socket = ws;
    ws.onopen = () => {
      if (socket === ws) onTransportOpen();
    };
    ws.onmessage = (event) => {
      try {
        handleFrame(JSON.parse(event.data));
      } catch {
        options.onError?.(new Error('realtime frame is not valid JSON'));
      }
    };
    ws.onerror = (event) => options.onError?.(event);
    ws.onclose = (event) => {
      if (socket === ws) onTransportClose(event);
    };
  }

  function connectSse() {
    const Impl = options.EventSourceImpl ?? globalThis.EventSource;
    if (!Impl) {
      throw new Error(
        'No EventSource implementation available; pass { EventSourceImpl } ' +
          '(browsers provide one natively).',
      );
    }
    setState(client.reconnectAttempts ? 'reconnecting' : 'connecting');
    const source = new Impl(
      appendParams(url, { token, channel: [...channels.keys()] }),
    );
    socket = source;
    source.onopen = () => {
      if (socket === source) onTransportOpen();
    };
    source.onmessage = (event) => {
      try {
        handleFrame(JSON.parse(event.data));
      } catch {
        options.onError?.(new Error('realtime frame is not valid JSON'));
      }
    };
    source.onerror = (event) => {
      options.onError?.(event);
      // EventSource retries natively while CONNECTING; only take over
      // reconnect/backoff once it has given up (CLOSED = 2).
      if (socket === source && source.readyState === 2) onTransportClose(event);
    };
  }

  function restartSse() {
    const current = socket;
    socket = null;
    current?.close?.();
    if (!manuallyClosed && channels.size) connectSse();
    else if (!channels.size) setState('closed');
  }

  return client;
}

export default createRealtimeClient;
