// Type declarations for @spanstack/auth.
import type { SpanstackClient } from '@spanstack/client';

export interface SpanstackUser {
  id: number | string;
  name: string;
  email: string;
  roles: string[];
  permissions?: string[];
  email_verified: boolean;
  [key: string]: unknown;
}

export interface AuthTokensPayload {
  user?: SpanstackUser;
  access_token: string;
  refresh_token: string;
  token_type: string;
  expires_in: number;
}

export interface AuthState {
  user: SpanstackUser | null;
  isAuthenticated: boolean;
  loading: boolean;
  initialized: boolean;
}

export interface AuthEndpoints {
  register: string;
  login: string;
  refresh: string;
  logout: string;
  me: string;
  forgotPassword: string;
  resetPassword: string;
  verifyEmail: string;
}

export interface SpanstackAuth {
  client: SpanstackClient;
  endpoints: AuthEndpoints;
  readonly user: SpanstackUser | null;
  readonly isAuthenticated: boolean;
  getState(): AuthState;
  subscribe(listener: (state: AuthState) => void): () => void;
  register(payload: { name: string; email: string; password: string }): Promise<AuthTokensPayload>;
  login(credentials: { email: string; password: string }): Promise<AuthTokensPayload>;
  refresh(): Promise<AuthTokensPayload>;
  me(): Promise<SpanstackUser | null>;
  init(): Promise<SpanstackUser | null>;
  logout(): Promise<{ logged_out: boolean }>;
  forgotPassword(email: string | { email: string }): Promise<unknown>;
  resetPassword(token: string | { token: string; password: string }, password?: string): Promise<unknown>;
  verifyEmail(token: string | { token: string }): Promise<unknown>;
  hasRole(role: string | string[], user?: SpanstackUser | null): boolean;
  hasPermission(permission: string | string[], user?: SpanstackUser | null): boolean;
}

export function createAuth(
  client: SpanstackClient,
  options?: { endpoints?: Partial<AuthEndpoints>; wireClient?: boolean },
): SpanstackAuth;
export default createAuth;
