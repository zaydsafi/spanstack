// Websocket helpers for the Studio backend channels:
//   /ws/terminal  interactive shell (input/output/resize messages)
//   /ws/events    file-change, task and log events
//   /ws/debug     .spans debugger protocol
//
// Messages are JSON objects with a `type` field; plain-text frames are
// also accepted (treated as terminal output / raw event text) so the
// frontend stays compatible with a minimal backend.

import { studioWsUrl } from "./api";

export interface StudioMessage {
  type: string;
  [key: string]: unknown;
}

export type WsStatus = "connecting" | "open" | "closed";

export interface StudioSocket {
  send(message: StudioMessage | string): void;
  close(): void;
  readonly status: WsStatus;
}

interface SocketOptions {
  onMessage: (message: StudioMessage) => void;
  onStatus?: (status: WsStatus) => void;
  /** Reconnect with capped backoff until `close()` is called. Default true. */
  reconnect?: boolean;
}

export function connectStudioSocket(path: string, options: SocketOptions): StudioSocket {
  let socket: WebSocket | null = null;
  let status: WsStatus = "connecting";
  let closedByUser = false;
  let attempt = 0;
  let timer: number | undefined;

  const setStatus = (next: WsStatus) => {
    status = next;
    options.onStatus?.(next);
  };

  const connect = () => {
    setStatus("connecting");
    socket = new WebSocket(studioWsUrl(path));
    socket.onopen = () => {
      attempt = 0;
      setStatus("open");
    };
    socket.onmessage = (event) => {
      const raw = String(event.data);
      try {
        const parsed = JSON.parse(raw) as StudioMessage;
        if (parsed && typeof parsed.type === "string") {
          options.onMessage(parsed);
          return;
        }
      } catch {
        /* plain-text frame */
      }
      options.onMessage({ type: "output", data: raw });
    };
    socket.onclose = () => {
      setStatus("closed");
      if (!closedByUser && options.reconnect !== false) {
        attempt += 1;
        const delay = Math.min(1000 * 2 ** attempt, 15000);
        timer = window.setTimeout(connect, delay);
      }
    };
    socket.onerror = () => socket?.close();
  };

  connect();

  return {
    send(message) {
      if (socket?.readyState === WebSocket.OPEN) {
        socket.send(typeof message === "string" ? message : JSON.stringify(message));
      }
    },
    close() {
      closedByUser = true;
      if (timer !== undefined) window.clearTimeout(timer);
      socket?.close();
    },
    get status() {
      return status;
    },
  };
}

/** Strip ANSI escape sequences for plain-text terminal rendering. */
export function stripAnsi(text: string): string {
  // eslint-disable-next-line no-control-regex
  return text.replace(/\u001b\[[0-9;?]*[ -/]*[@-~]/g, "").replace(/\r\n/g, "\n");
}
