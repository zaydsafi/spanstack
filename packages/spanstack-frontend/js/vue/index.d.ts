// Type declarations for @spanstack/vue.
import type { App, Plugin } from 'vue';
import type { SpanstackAuth } from '@spanstack/auth';
import type { SpanstackClient, QueryCache, QueryKey } from '@spanstack/client';
import type { VueAuth, VueMutation, VueQuery } from './core';
export * from './core';
export { createMutation, createQueryCache } from '@spanstack/client';
export const defaultQueryCache: QueryCache;
export const SpanstackVue: Plugin<[options: {
  auth?: SpanstackAuth; client?: SpanstackClient; queryCache?: QueryCache; init?: boolean;
}]>;
export function useSpanstackClient(): SpanstackClient;
export function useAuth(): VueAuth;
export function useQuery<T>(key: QueryKey, fetcher: () => Promise<T>,
  options?: { staleTime?: number; enabled?: boolean }): VueQuery<T>;
export function useMutation<TData = unknown, TVariables = unknown>(options: {
  mutationFn: (variables: TVariables) => Promise<TData>;
  onSuccess?: (data: TData, variables: TVariables) => void;
  onError?: (error: unknown, variables: TVariables) => void;
  invalidate?: QueryKey | QueryKey[];
}): VueMutation<TData, TVariables>;
export function invalidateQueries(keyOrPrefix?: QueryKey, cache?: QueryCache): number;
export default SpanstackVue;
