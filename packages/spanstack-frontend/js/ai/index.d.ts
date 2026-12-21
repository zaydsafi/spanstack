// Type declarations for @spanstack/ai.

export interface AIUsage {
  prompt_tokens: number;
  completion_tokens: number;
  embedding_tokens: number;
  total_tokens?: number;
  [key: string]: unknown;
}

export interface ChatMessage {
  role: 'system' | 'user' | 'assistant' | 'tool';
  content: string;
  [key: string]: unknown;
}

export interface ChatResult {
  text: string;
  provider: string;
  model: string;
  usage: AIUsage;
  [key: string]: unknown;
}

export interface StreamChunk {
  delta?: string;
  done?: boolean;
  provider?: string;
  model?: string;
  usage?: AIUsage;
  [key: string]: unknown;
}

export interface RagSource {
  citation: number;
  source: string;
  score: number;
  text: string;
  metadata?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface RagAnswer {
  text: string;
  sources: RagSource[];
  citations: number[];
  [key: string]: unknown;
}

export interface AgentStep {
  kind: 'tool' | 'final' | 'error';
  tool_name?: string | null;
  arguments?: Record<string, unknown>;
  result?: unknown;
  error?: string | null;
  latency_ms?: number;
  [key: string]: unknown;
}

export interface AgentResult {
  text: string;
  steps: AgentStep[];
  stopped_reason: string;
  usage: AIUsage;
  [key: string]: unknown;
}

export interface UsageReport {
  records: number;
  prompt_tokens: number;
  completion_tokens: number;
  embedding_tokens: number;
  total_cost_usd: number;
  cost_today_usd?: number;
  by_provider?: Array<Record<string, unknown>>;
  [key: string]: unknown;
}

export interface AIEndpoints {
  chat: string;
  stream: string;
  ragAsk: string;
  agentRun: string;
  usage: string;
}

export interface AIClientOptions {
  baseUrl?: string;
  fetch?: typeof fetch;
  /** App auth token (not a provider API key): string or (async) getter. */
  token?: string | (() => string | null | undefined | Promise<string | null | undefined>);
  headers?: Record<string, string>;
  /** Milliseconds; default 30000, 0 disables. Applies until response headers. */
  timeout?: number;
  endpoints?: Partial<AIEndpoints>;
}

export interface CallOptions {
  system?: string;
  model?: string;
  namespace?: string;
  topK?: number;
  top_k?: number;
  maxSteps?: number;
  max_steps?: number;
  headers?: Record<string, string>;
  timeout?: number;
  signal?: AbortSignal;
}

export interface SpanstackAIClient {
  baseUrl: string;
  endpoints: AIEndpoints;
  chat(message: string | ChatMessage[] | Record<string, unknown>, options?: CallOptions): Promise<ChatResult>;
  stream(
    message: string | ChatMessage[] | Record<string, unknown>,
    options?: CallOptions,
  ): AsyncIterable<StreamChunk>;
  ragAsk(question: string | Record<string, unknown>, options?: CallOptions): Promise<RagAnswer>;
  agentRun(task: string | Record<string, unknown>, options?: CallOptions): Promise<AgentResult>;
  usage(options?: CallOptions): Promise<UsageReport>;
}

export declare class SpanstackAIError extends Error {
  status: number;
  code: string;
  body: unknown;
  constructor(
    message: string,
    options?: { status?: number; code?: string; body?: unknown; cause?: unknown },
  );
}

export declare class AIValidationError extends SpanstackAIError {
  fields: Record<string, string[]>;
  errors: Record<string, string[]>;
}

export declare class AIAuthError extends SpanstackAIError {}

export declare class AINetworkError extends SpanstackAIError {}

export declare class AITimeoutError extends SpanstackAIError {
  timeout: number | null;
}

export declare function aiErrorFromResponse(status: number, body: unknown): SpanstackAIError;

export declare function parseSSEStream(
  source: ReadableStream | AsyncIterable<string | Uint8Array> | string,
): AsyncIterable<StreamChunk>;

export declare function collectStream(
  stream: AsyncIterable<StreamChunk>,
): Promise<{ text: string; chunks: StreamChunk[]; usage: AIUsage | null }>;

export declare function createAIClient(options?: AIClientOptions): SpanstackAIClient;
export default createAIClient;
