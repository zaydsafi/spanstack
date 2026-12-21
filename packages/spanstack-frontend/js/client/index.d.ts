// Type declarations for @spanstack/client (hand-written, zero-dependency).

export interface TokenPair {
  accessToken?: string | null;
  refreshToken?: string | null;
}

export interface TokenStore {
  getAccessToken(): string | null | Promise<string | null>;
  getRefreshToken(): string | null | Promise<string | null>;
  setTokens(tokens: TokenPair): void | Promise<void>;
  clear(): void | Promise<void>;
  get?(): TokenPair;
  set?(tokens: TokenPair): void;
}

export function memoryTokenStore(initial?: TokenPair): Required<TokenStore>;
export function localStorageTokenStore(options?: {
  prefix?: string;
  accessKey?: string;
  refreshKey?: string;
  storage?: Storage;
}): Required<TokenStore>;
export function cookieTokenStore(options?: {
  accessName?: string;
  refreshName?: string;
  path?: string;
  maxAge?: number;
  sameSite?: string;
  secure?: boolean;
  document?: Document;
}): Required<TokenStore>;
export function normalizeTokenStore(store?: TokenStore | null): {
  raw: TokenStore;
  getAccessToken(): Promise<string | null>;
  getRefreshToken(): Promise<string | null>;
  setTokens(tokens: TokenPair): Promise<void>;
  clear(): Promise<void>;
};

export class SpanstackError extends Error {
  status: number;
  code: string;
  body: unknown;
  headers?: Record<string, string>;
  cause?: unknown;
  constructor(message: string, options?: { status?: number; code?: string; body?: unknown; cause?: unknown });
}
export class ValidationError extends SpanstackError {
  fields: Record<string, string[]>;
  errors: Record<string, string[]>;
  constructor(message: string, options?: { status?: number; body?: unknown; fields?: Record<string, string[]> });
}
export class AuthError extends SpanstackError {}
export class NetworkError extends SpanstackError {}
export class TimeoutError extends SpanstackError {
  timeout: number | null;
}
export function errorFromResponse(status: number, body: unknown): SpanstackError;

export interface RetryOptions {
  retries?: number;
  baseDelay?: number;
  maxDelay?: number;
}

export interface RequestOptions {
  body?: unknown;
  query?: Record<string, unknown>;
  params?: Record<string, unknown>;
  headers?: Record<string, string>;
  /** Return { status, headers, body } instead of unwrapped data. */
  raw?: boolean;
  /** Set false to skip Bearer injection and refresh-on-401. */
  auth?: boolean;
  skipRefresh?: boolean;
  timeout?: number;
  retry?: boolean | number | RetryOptions;
  signal?: AbortSignal;
  credentials?: RequestCredentials;
}

export interface RawResponse<T = unknown> {
  status: number;
  headers: Record<string, string>;
  body: T;
}

export interface ClientOptions {
  baseUrl?: string;
  fetch?: typeof fetch;
  tokenStore?: TokenStore;
  timeout?: number;
  retry?: boolean | number | RetryOptions;
  headers?: Record<string, string>;
  refresh?: (refreshToken: string) => Promise<Record<string, unknown>>;
  refreshPath?: string;
  onAuthFailure?: (error: unknown) => void;
  WebSocketImpl?: typeof WebSocket;
  EventSourceImpl?: typeof EventSource;
  XMLHttpRequestImpl?: typeof XMLHttpRequest;
  sleep?: (ms: number) => Promise<void>;
  random?: () => number;
}

export interface UploadOptions extends RequestOptions {
  fields?: Record<string, unknown>;
  fieldName?: string;
  filename?: string;
  method?: string;
  onProgress?: (progress: {
    loaded: number;
    total: number;
    lengthComputable: boolean;
    percent: number | null;
  }) => void;
  XMLHttpRequestImpl?: typeof XMLHttpRequest;
}

export interface WebSocketWrapper {
  url: string;
  reconnectAttempts: number;
  readonly socket: WebSocket | null;
  readonly readyState: number;
  send(data: string | ArrayBuffer | Blob): void;
  sendJson(value: unknown): void;
  close(code?: number, reason?: string): void;
}

export interface WebSocketOptions {
  protocols?: string | string[];
  WebSocketImpl?: typeof WebSocket;
  reconnect?: boolean;
  maxRetries?: number;
  baseDelay?: number;
  maxDelay?: number;
  onMessage?: (data: unknown, event: MessageEvent, wrapper: WebSocketWrapper) => void;
  onOpen?: (event: Event, wrapper: WebSocketWrapper) => void;
  onClose?: (event: CloseEvent, wrapper: WebSocketWrapper) => void;
  onError?: (event: Event, wrapper: WebSocketWrapper) => void;
  setTimeoutImpl?: typeof setTimeout;
  clearTimeoutImpl?: typeof clearTimeout;
}

export interface EventSourceWrapper {
  source: EventSource;
  url: string;
  readonly readyState: number;
  close(): void;
}

export interface EventSourceOptions {
  EventSourceImpl?: typeof EventSource;
  withCredentials?: boolean;
  onMessage?: (data: unknown, event: MessageEvent) => void;
  onOpen?: (event: Event) => void;
  onError?: (event: Event) => void;
  events?: Record<string, (data: unknown, event: MessageEvent) => void>;
}

export interface SpanstackClient {
  baseUrl: string;
  tokenStore: ReturnType<typeof normalizeTokenStore>;
  request<T = unknown>(method: string, path: string, options?: RequestOptions): Promise<T>;
  get<T = unknown>(path: string, options?: RequestOptions): Promise<T>;
  post<T = unknown>(path: string, body?: unknown, options?: RequestOptions): Promise<T>;
  put<T = unknown>(path: string, body?: unknown, options?: RequestOptions): Promise<T>;
  patch<T = unknown>(path: string, body?: unknown, options?: RequestOptions): Promise<T>;
  delete<T = unknown>(path: string, options?: RequestOptions): Promise<T>;
  head<T = unknown>(path: string, options?: RequestOptions): Promise<T>;
  upload<T = unknown>(path: string, file: Blob | File | null, options?: UploadOptions): Promise<T>;
  refresh(): Promise<string>;
  setRefreshHandler(handler: ClientOptions['refresh']): void;
  setOnAuthFailure(handler: ClientOptions['onAuthFailure']): void;
  websocket(path: string, options?: WebSocketOptions): WebSocketWrapper;
  events(path: string, options?: EventSourceOptions): EventSourceWrapper;
}

export function createClient(options?: ClientOptions): SpanstackClient;
export default createClient;

export function resolveWebSocketUrl(baseUrl: string, path: string): string;
export function createWebSocket(url: string, options?: WebSocketOptions): WebSocketWrapper;
export function createEventSource(url: string, options?: EventSourceOptions): EventSourceWrapper;

// --- form helper -----------------------------------------------------------
export function mapValidationErrors(error: unknown): Record<string, string>;
export interface FormState<T extends Record<string, unknown>> {
  values: T;
  errors: Record<string, string>;
  submitting: boolean;
  submitError: unknown;
  touched: Record<string, boolean>;
}
export interface SpanstackForm<T extends Record<string, unknown>> extends FormState<T> {
  subscribe(listener: (state: FormState<T>) => void): () => void;
  getState(): FormState<T>;
  setFieldValue(name: string, value: unknown): void;
  setValues(values: Partial<T>): void;
  setErrors(errors: Record<string, string>): void;
  handleChange(name: string, value: unknown): void;
  handleChange(event: { target: { name: string; value: unknown; type?: string; checked?: boolean } }): void;
  handleBlur(nameOrEvent: string | { target: { name: string } }): void;
  reset(values?: T): void;
  submit(event?: { preventDefault?: () => void }): Promise<unknown>;
}
export function createForm<T extends Record<string, unknown>>(options: {
  initialValues: T;
  onSubmit: (values: T, form: SpanstackForm<T>) => unknown | Promise<unknown>;
  validate?: (values: T) => Record<string, string> | Promise<Record<string, string>>;
  rethrow?: boolean;
}): SpanstackForm<T>;

// --- query cache / mutation core ------------------------------------------
export type QueryKey = string | unknown[];
export interface QueryEntry<T = unknown> {
  key: QueryKey;
  data: T | undefined;
  error: unknown;
  status: 'idle' | 'loading' | 'success' | 'error';
  updatedAt: number;
  isStale: boolean;
  isLoading: boolean;
}
export interface QueryCache {
  fetchQuery<T>(key: QueryKey, fetcher: () => Promise<T>, options?: { staleTime?: number; force?: boolean }): Promise<T>;
  getQueryData<T = unknown>(key: QueryKey): T | undefined;
  getEntry<T = unknown>(key: QueryKey): QueryEntry<T> | undefined;
  setQueryData<T>(key: QueryKey, data: T | ((old: T | undefined) => T)): T;
  invalidateQueries(keyOrPrefix?: QueryKey): number;
  removeQueries(keyOrPrefix?: QueryKey): number;
  subscribe<T = unknown>(key: QueryKey, listener: (entry: QueryEntry<T>) => void): () => void;
  clear(): void;
  readonly size: number;
}
export function createQueryCache(options?: { staleTime?: number; now?: () => number }): QueryCache;
export function hashQueryKey(key: QueryKey): string;

export interface MutationState<TData = unknown, TVariables = unknown> {
  status: 'idle' | 'pending' | 'success' | 'error';
  data: TData | undefined;
  error: unknown;
  variables: TVariables | undefined;
  isPending: boolean;
}
export interface Mutation<TData = unknown, TVariables = unknown> extends MutationState<TData, TVariables> {
  subscribe(listener: (state: MutationState<TData, TVariables>) => void): () => void;
  getState(): MutationState<TData, TVariables>;
  mutate(variables: TVariables): Promise<TData>;
  reset(): void;
}
export function createMutation<TData = unknown, TVariables = unknown>(options: {
  mutationFn: (variables: TVariables) => Promise<TData>;
  onSuccess?: (data: TData, variables: TVariables) => void | Promise<void>;
  onError?: (error: unknown, variables: TVariables) => void | Promise<void>;
  onSettled?: (data: TData | undefined, error: unknown, variables: TVariables) => void | Promise<void>;
  invalidate?: QueryKey | QueryKey[];
  queryCache?: QueryCache;
}): Mutation<TData, TVariables>;
