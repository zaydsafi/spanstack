// WebSocket + SSE wrappers with reconnect backoff. The WebSocket /
// EventSource implementations are injectable for tests and non-browser use.

export function resolveWebSocketUrl(baseUrl, path) {
  if (/^wss?:\/\//i.test(path)) return path;
  if (/^https?:\/\//i.test(path)) return path.replace(/^http/i, 'ws');
  if (baseUrl) {
    const base = baseUrl.replace(/\/+$/, '');
    const wsBase = base.replace(/^http/i, 'ws');
    return `${wsBase}${path.startsWith('/') ? path : `/${path}`}`;
  }
  if (typeof location !== 'undefined') {
    const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
    return `${protocol}//${location.host}${path.startsWith('/') ? path : `/${path}`}`;
  }
  return path;
}

/**
 * createWebSocket(url, options) -> wrapper
 * options: protocols, WebSocketImpl, reconnect (default true),
 *   maxRetries (default Infinity), baseDelay (500), maxDelay (15000),
 *   onMessage(data, event) — data is JSON-parsed when possible,
 *   onOpen(event), onClose(event), onError(event), setTimeoutImpl/clearTimeoutImpl
 * wrapper: send(data) (queued while connecting), sendJson(value),
 *   close(code?, reason?) — manual close never reconnects,
 *   readyState, socket (raw), reconnectAttempts
 */
export function createWebSocket(url, options = {}) {
  const Impl = options.WebSocketImpl ?? globalThis.WebSocket;
  if (typeof Impl !== 'function') {
    throw new Error(
      'No WebSocket implementation available; pass { WebSocketImpl } (browsers provide one natively).',
    );
  }
  const setTimeoutImpl = options.setTimeoutImpl ?? globalThis.setTimeout;
  const clearTimeoutImpl = options.clearTimeoutImpl ?? globalThis.clearTimeout;
  const baseDelay = options.baseDelay ?? 500;
  const maxDelay = options.maxDelay ?? 15000;
  const maxRetries = options.maxRetries ?? Infinity;
  const queue = [];
  let socket = null;
  let manuallyClosed = false;
  let reconnectTimer = null;

  const wrapper = {
    url,
    reconnectAttempts: 0,
    get socket() {
      return socket;
    },
    get readyState() {
      return socket ? socket.readyState : 3; // CLOSED
    },
    send(data) {
      if (socket && socket.readyState === 1) socket.send(data);
      else if (!manuallyClosed) queue.push(data);
    },
    sendJson(value) {
      wrapper.send(JSON.stringify(value));
    },
    close(code, reason) {
      manuallyClosed = true;
      if (reconnectTimer !== null) clearTimeoutImpl(reconnectTimer);
      reconnectTimer = null;
      queue.length = 0;
      socket?.close?.(code, reason);
    },
  };

  function connect() {
    socket = options.protocols ? new Impl(url, options.protocols) : new Impl(url);
    socket.onopen = (event) => {
      wrapper.reconnectAttempts = 0;
      while (queue.length > 0 && socket.readyState === 1) socket.send(queue.shift());
      options.onOpen?.(event, wrapper);
    };
    socket.onmessage = (event) => {
      let data = event?.data;
      if (typeof data === 'string') {
        try {
          data = JSON.parse(data);
        } catch {
          /* plain text frame: pass through */
        }
      }
      options.onMessage?.(data, event, wrapper);
    };
    socket.onerror = (event) => options.onError?.(event, wrapper);
    socket.onclose = (event) => {
      options.onClose?.(event, wrapper);
      if (manuallyClosed || options.reconnect === false) return;
      if (wrapper.reconnectAttempts >= maxRetries) return;
      const delay = Math.min(maxDelay, baseDelay * 2 ** wrapper.reconnectAttempts);
      wrapper.reconnectAttempts += 1;
      reconnectTimer = setTimeoutImpl(() => {
        reconnectTimer = null;
        if (!manuallyClosed) connect();
      }, delay);
    };
  }
  connect();
  return wrapper;
}

/**
 * createEventSource(url, options) -> wrapper around EventSource (SSE).
 * Browsers reconnect automatically; this adds JSON parsing, named-event
 * listeners and an injectable implementation. Note: EventSource cannot
 * send Authorization headers — use cookie auth or a short-lived query
 * token for protected streams.
 */
export function createEventSource(url, options = {}) {
  const Impl = options.EventSourceImpl ?? globalThis.EventSource;
  if (typeof Impl !== 'function') {
    throw new Error(
      'No EventSource implementation available; pass { EventSourceImpl } (browsers provide one natively).',
    );
  }
  const source = new Impl(url, { withCredentials: Boolean(options.withCredentials) });
  const parse = (event) => {
    let data = event?.data;
    if (typeof data === 'string') {
      try {
        data = JSON.parse(data);
      } catch {
        /* plain text */
      }
    }
    return data;
  };
  if (options.onMessage) {
    source.onmessage = (event) => options.onMessage(parse(event), event);
  }
  if (options.onError) source.onerror = options.onError;
  if (options.onOpen) source.onopen = options.onOpen;
  for (const [name, handler] of Object.entries(options.events ?? {})) {
    source.addEventListener?.(name, (event) => handler(parse(event), event));
  }
  return {
    source,
    url,
    get readyState() {
      return source.readyState;
    },
    close() {
      source.close?.();
    },
  };
}
