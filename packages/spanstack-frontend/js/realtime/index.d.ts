// Type declarations for @spanstack/realtime (hand-written, zero-dependency).

export interface RealtimeFrame {
  type: string;
  channel?: string;
  event?: string;
  data?: unknown;
  members?: PresenceMember[];
  error?: string;
  id?: number;
}

export interface PresenceMember {
  id: string | number;
  [key: string]: unknown;
}

export interface PresenceCallbacks {
  onMembers?: (members: PresenceMember[]) => void;
  onMemberAdded?: (member: PresenceMember, members: PresenceMember[]) => void;
  onMemberRemoved?: (member: PresenceMember, members: PresenceMember[]) => void;
}

export interface SubscribeOptions extends PresenceCallbacks {
  onSubscribed?: (frame: RealtimeFrame) => void;
  onError?: (frame: RealtimeFrame) => void;
}

export interface Channel {
  readonly name: string;
  members: PresenceMember[];
  subscribed: boolean;
  bind(
    event: string,
    callback: (data: unknown, frame: RealtimeFrame) => void,
  ): () => void;
  unbind(event?: string, callback?: (data: unknown, frame: RealtimeFrame) => void): void;
  onPresence(callbacks: PresenceCallbacks): Channel;
  publish(event: string, data?: unknown): void;
  unsubscribe(): void;
}

export type RealtimeState = 'closed' | 'connecting' | 'open' | 'reconnecting';

export interface RealtimeClientOptions {
  url: string;
  transport?: 'websocket' | 'sse';
  token?: string;
  WebSocketImpl?: typeof WebSocket;
  EventSourceImpl?: typeof EventSource;
  reconnect?: boolean;
  baseDelay?: number;
  maxDelay?: number;
  maxRetries?: number;
  heartbeatMs?: number;
  setTimeoutImpl?: typeof setTimeout;
  clearTimeoutImpl?: typeof clearTimeout;
  setIntervalImpl?: typeof setInterval;
  clearIntervalImpl?: typeof clearInterval;
  onOpen?: () => void;
  onClose?: (event: unknown) => void;
  onError?: (error: unknown) => void;
  onStateChange?: (state: RealtimeState) => void;
}

export interface RealtimeClient {
  readonly state: RealtimeState;
  readonly reconnectAttempts: number;
  subscribe(channel: string, options?: SubscribeOptions): Channel;
  unsubscribe(channel: string): void;
  channel(name: string): Channel | null;
  connect(): void;
  disconnect(): void;
}

export function createRealtimeClient(options: RealtimeClientOptions): RealtimeClient;

export default createRealtimeClient;
