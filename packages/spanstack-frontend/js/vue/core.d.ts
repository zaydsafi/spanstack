// Framework-free core of @spanstack/vue (injected primitives).
import type { ComputedRef, Ref } from 'vue';
import type { SpanstackAuth, AuthState, SpanstackUser } from '@spanstack/auth';
import type { QueryCache, QueryKey, createMutation } from '@spanstack/client';
export const SPANSTACK_AUTH_KEY: string;
export const SPANSTACK_CLIENT_KEY: string;
export const SPANSTACK_QUERY_CACHE_KEY: string;
export interface VuePrimitives {
  ref: typeof import('vue').ref;
  reactive: typeof import('vue').reactive;
  computed: typeof import('vue').computed;
}
export interface VueAuth {
  state: AuthState;
  user: ComputedRef<SpanstackUser | null>;
  isAuthenticated: ComputedRef<boolean>;
  loading: ComputedRef<boolean>;
  login: SpanstackAuth['login']; register: SpanstackAuth['register']; logout: SpanstackAuth['logout'];
  me: SpanstackAuth['me']; refresh: SpanstackAuth['refresh'];
  forgotPassword: SpanstackAuth['forgotPassword']; resetPassword: SpanstackAuth['resetPassword'];
  verifyEmail: SpanstackAuth['verifyEmail']; hasRole: SpanstackAuth['hasRole'];
  hasPermission: SpanstackAuth['hasPermission'];
  dispose(): void;
}
export function createVueAuth(auth: SpanstackAuth, primitives: VuePrimitives): VueAuth;
export interface VueQuery<T = unknown> {
  data: ComputedRef<T | undefined>; error: ComputedRef<unknown>;
  status: ComputedRef<string>; isLoading: ComputedRef<boolean>;
  isError: ComputedRef<boolean>; isSuccess: ComputedRef<boolean>;
  refetch(): Promise<T>; dispose(): void;
}
export function createVueQuery<T>(cache: QueryCache, key: QueryKey,
  fetcher: () => Promise<T>, primitives: VuePrimitives,
  options?: { staleTime?: number; enabled?: boolean }): VueQuery<T>;
export interface VueMutation<TData = unknown, TVariables = unknown> {
  status: ComputedRef<string>; data: ComputedRef<TData | undefined>;
  error: ComputedRef<unknown>; isPending: ComputedRef<boolean>;
  mutate(variables: TVariables): Promise<TData>;
  mutateAsync(variables: TVariables): Promise<TData>;
  reset(): void; dispose(): void;
}
export function createVueMutation<TData, TVariables>(
  factory: typeof createMutation, cache: QueryCache, primitives: VuePrimitives,
  options: { mutationFn: (variables: TVariables) => Promise<TData>;
    onSuccess?: (data: TData, variables: TVariables) => void;
    onError?: (error: unknown, variables: TVariables) => void;
    invalidate?: QueryKey | QueryKey[] }): VueMutation<TData, TVariables>;
