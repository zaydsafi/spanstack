// Type declarations for @spanstack/react.
import type { ReactElement, ReactNode } from 'react';
import type { SpanstackAuth, AuthState, SpanstackUser } from '@spanstack/auth';
import type { SpanstackClient, QueryCache, QueryKey, MutationState } from '@spanstack/client';
import type { QueryResult } from './core';
export { createMutation, createQueryCache, hashQueryKey } from '@spanstack/client';
export { bindAuthState, normalizeQueryArgs, queryResult } from './core';
export type { QueryResult } from './core';
export const defaultQueryCache: QueryCache;
export interface SpanstackContextValue extends AuthState {
  auth: SpanstackAuth; client: SpanstackClient | null; queryCache: QueryCache;
}
export function AuthProvider(props: {
  auth: SpanstackAuth; client?: SpanstackClient; queryCache?: QueryCache; children?: ReactNode;
}): ReactElement;
export function useSpanstack(): SpanstackContextValue;
export interface UseAuth extends AuthState {
  user: SpanstackUser | null;
  login: SpanstackAuth['login']; register: SpanstackAuth['register']; logout: SpanstackAuth['logout'];
  me: SpanstackAuth['me']; refresh: SpanstackAuth['refresh'];
  forgotPassword: SpanstackAuth['forgotPassword']; resetPassword: SpanstackAuth['resetPassword'];
  verifyEmail: SpanstackAuth['verifyEmail']; hasRole: SpanstackAuth['hasRole'];
  hasPermission: SpanstackAuth['hasPermission'];
}
export function useAuth(): UseAuth;
export function useQuery<T>(key: QueryKey, fetcher: () => Promise<T>,
  options?: { staleTime?: number; enabled?: boolean }): QueryResult<T>;
export function useQuery<T>(options: { queryKey: QueryKey; queryFn: () => Promise<T>;
  staleTime?: number; enabled?: boolean }): QueryResult<T>;
export interface UseMutation<TData, TVariables> extends MutationState<TData, TVariables> {
  mutate(variables: TVariables): Promise<TData>;
  mutateAsync(variables: TVariables): Promise<TData>;
  reset(): void;
}
export function useMutation<TData = unknown, TVariables = unknown>(options: {
  mutationFn: (variables: TVariables) => Promise<TData>;
  onSuccess?: (data: TData, variables: TVariables) => void;
  onError?: (error: unknown, variables: TVariables) => void;
  onSettled?: (data: TData | undefined, error: unknown, variables: TVariables) => void;
  invalidate?: QueryKey | QueryKey[];
}): UseMutation<TData, TVariables>;
export function invalidateQueries(keyOrPrefix?: QueryKey, cache?: QueryCache): number;
export default AuthProvider;
