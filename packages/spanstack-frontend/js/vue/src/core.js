// Framework-free core for @spanstack/vue: composable logic built on injected
// Vue primitives ({ ref, reactive, computed }), so it is node-testable with
// a minimal stub and no Vue install. src/index.js passes the real imports.

export const SPANSTACK_AUTH_KEY = 'spanstack:auth';
export const SPANSTACK_CLIENT_KEY = 'spanstack:client';
export const SPANSTACK_QUERY_CACHE_KEY = 'spanstack:query-cache';

/**
 * Reactive auth state bound to an @spanstack/auth store.
 * Returns { state (reactive), user, isAuthenticated, loading (computed),
 *           login, register, logout, me, hasRole, hasPermission, dispose }.
 */
export function createVueAuth(auth, primitives) {
  const { reactive, computed } = primitives;
  const state = reactive({ ...auth.getState() });
  const dispose = auth.subscribe((next) => Object.assign(state, next));
  return {
    state,
    user: computed(() => state.user),
    isAuthenticated: computed(() => state.isAuthenticated),
    loading: computed(() => state.loading),
    login: (credentials) => auth.login(credentials),
    register: (payload) => auth.register(payload),
    logout: () => auth.logout(),
    me: () => auth.me(),
    refresh: () => auth.refresh(),
    forgotPassword: (email) => auth.forgotPassword(email),
    resetPassword: (token, password) => auth.resetPassword(token, password),
    verifyEmail: (token) => auth.verifyEmail(token),
    hasRole: (role) => auth.hasRole(role),
    hasPermission: (permission) => auth.hasPermission(permission),
    dispose,
  };
}

/**
 * Query composable logic on an injected query cache (from @spanstack/client
 * createQueryCache). Returns refs: data, error, status, isLoading,
 * isError, isSuccess, plus refetch() and dispose().
 */
export function createVueQuery(cache, key, fetcher, primitives, options = {}) {
  const { ref, computed } = primitives;
  const entry = ref(cache.getEntry(key) ?? null);
  const dispose = cache.subscribe(key, (snap) => {
    entry.value = snap;
    if (snap.isStale && options.enabled !== false && snap.status !== 'loading') {
      cache.fetchQuery(key, fetcher, { staleTime: options.staleTime }).catch(() => {});
    }
  });
  const refetch = () =>
    cache.fetchQuery(key, fetcher, { staleTime: options.staleTime, force: true });
  if (options.enabled !== false) {
    cache.fetchQuery(key, fetcher, { staleTime: options.staleTime }).catch(() => {});
  }
  return {
    data: computed(() => entry.value?.data),
    error: computed(() => entry.value?.error ?? null),
    status: computed(() => entry.value?.status ?? 'idle'),
    isLoading: computed(() => !entry.value || entry.value.status === 'loading' || entry.value.status === 'idle'),
    isError: computed(() => entry.value?.status === 'error'),
    isSuccess: computed(() => entry.value?.status === 'success'),
    refetch,
    dispose,
  };
}

/** Mutation composable logic on an injected createMutation factory. */
export function createVueMutation(createMutation, cache, primitives, options) {
  const { ref, computed } = primitives;
  const mutation = createMutation({ ...options, queryCache: cache });
  const state = ref(mutation.getState());
  const dispose = mutation.subscribe((next) => {
    state.value = next;
  });
  return {
    status: computed(() => state.value.status),
    data: computed(() => state.value.data),
    error: computed(() => state.value.error),
    isPending: computed(() => state.value.isPending),
    mutate: (variables) => mutation.mutate(variables),
    mutateAsync: (variables) => mutation.mutate(variables),
    reset: () => mutation.reset(),
    dispose,
  };
}
