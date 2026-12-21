// @spanstack/react — React bindings for Spanstack. Plain JS (no JSX in this
// package, so it needs no build step): AuthProvider, useAuth, useQuery,
// useMutation. React is a peer dependency; @spanstack/client + @spanstack/auth
// provide the framework-free cores (createQueryCache is re-exported here).
//
//   const client = createClient({ baseUrl });
//   const auth = createAuth(client);
//   <AuthProvider auth={auth} client={client}><App /></AuthProvider>
//   const { user, login, logout } = useAuth();
//   const { data, isLoading } = useQuery(['notes'], () => client.get('/api/notes'));

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { createMutation, createQueryCache, hashQueryKey } from '@spanstack/client';
import { bindAuthState, normalizeQueryArgs, queryResult } from './core.js';

export { createMutation, createQueryCache, hashQueryKey } from '@spanstack/client';
export { bindAuthState, normalizeQueryArgs, queryResult } from './core.js';

const SpanstackContext = createContext(null);

// Module-level default cache; AuthProvider may supply its own via
// the `queryCache` prop (recommended for tests / multiple apps).
export const defaultQueryCache = createQueryCache();

export function useSpanstack() {
  const ctx = useContext(SpanstackContext);
  if (!ctx) throw new Error('useSpanstack/useAuth/useQuery must be used inside <AuthProvider>.');
  return ctx;
}

export function AuthProvider({ auth, client, queryCache, children }) {
  const [authState, setAuthState] = useState(() => auth?.getState() ?? {
    user: null, isAuthenticated: false, loading: false, initialized: false,
  });
  useEffect(() => {
    if (!auth) return undefined;
    const unsubscribe = bindAuthState(auth, setAuthState);
    if (!auth.getState().initialized) auth.init();
    return unsubscribe;
  }, [auth]);
  const value = useMemo(
    () => ({
      auth,
      client: client ?? auth?.client ?? null,
      queryCache: queryCache ?? defaultQueryCache,
      ...authState,
    }),
    [auth, client, queryCache, authState],
  );
  return React.createElement(SpanstackContext.Provider, { value }, children);
}

/** { user, isAuthenticated, loading, login, register, logout, me, hasRole, ... } */
export function useAuth() {
  const ctx = useSpanstack();
  const { auth } = ctx;
  return {
    user: ctx.user,
    isAuthenticated: ctx.isAuthenticated,
    loading: ctx.loading,
    initialized: ctx.initialized,
    login: useCallback((credentials) => auth.login(credentials), [auth]),
    register: useCallback((payload) => auth.register(payload), [auth]),
    logout: useCallback(() => auth.logout(), [auth]),
    me: useCallback(() => auth.me(), [auth]),
    refresh: useCallback(() => auth.refresh(), [auth]),
    forgotPassword: useCallback((email) => auth.forgotPassword(email), [auth]),
    resetPassword: useCallback((token, password) => auth.resetPassword(token, password), [auth]),
    verifyEmail: useCallback((token) => auth.verifyEmail(token), [auth]),
    hasRole: useCallback((role) => auth.hasRole(role), [auth]),
    hasPermission: useCallback((permission) => auth.hasPermission(permission), [auth]),
  };
}

/**
 * useQuery(key, fetcher, { staleTime, enabled }) or
 * useQuery({ queryKey, queryFn, staleTime, enabled }).
 * Backed by the shared query cache: in-flight dedupe, staleTime freshness,
 * invalidateQueries(keyOrPrefix) from @spanstack/client marks entries stale;
 * subscribed hooks refetch when their entry is invalidated.
 */
export function useQuery(keyOrOptions, fetcherArg, optionsArg) {
  const ctx = useContext(SpanstackContext);
  const cache = ctx?.queryCache ?? defaultQueryCache;
  const { key, fetcher, options } = normalizeQueryArgs(keyOrOptions, fetcherArg, optionsArg);
  const hash = hashQueryKey(key);
  const fetcherRef = useRef(fetcher);
  fetcherRef.current = fetcher;
  const [entry, setEntry] = useState(() => cache.getEntry(key));

  const refetch = useCallback(
    () => cache.fetchQuery(key, () => fetcherRef.current(), {
      staleTime: options.staleTime,
      force: true,
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [cache, hash],
  );

  useEffect(() => {
    setEntry(cache.getEntry(key));
    const unsubscribe = cache.subscribe(key, (snap) => {
      setEntry(snap);
      if (snap.isStale && options.enabled !== false && snap.status !== 'loading') {
        cache
          .fetchQuery(key, () => fetcherRef.current(), { staleTime: options.staleTime })
          .catch(() => {});
      }
    });
    if (options.enabled !== false) {
      cache
        .fetchQuery(key, () => fetcherRef.current(), { staleTime: options.staleTime })
        .catch(() => {});
    }
    return unsubscribe;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cache, hash, options.enabled]);

  return queryResult(entry, refetch);
}

/** useMutation({ mutationFn, onSuccess, onError, invalidate }) */
export function useMutation(options) {
  const ctx = useContext(SpanstackContext);
  const cache = ctx?.queryCache ?? defaultQueryCache;
  const optionsRef = useRef(options);
  optionsRef.current = options;
  const mutationRef = useRef(null);
  if (!mutationRef.current) {
    mutationRef.current = createMutation({
      mutationFn: (variables) => optionsRef.current.mutationFn(variables),
      onSuccess: (...args) => optionsRef.current.onSuccess?.(...args),
      onError: (...args) => optionsRef.current.onError?.(...args),
      onSettled: (...args) => optionsRef.current.onSettled?.(...args),
      get invalidate() {
        return optionsRef.current.invalidate;
      },
      queryCache: cache,
    });
  }
  const [state, setState] = useState(() => mutationRef.current.getState());
  useEffect(() => mutationRef.current.subscribe(setState), []);
  const mutate = useCallback((variables) => mutationRef.current.mutate(variables), []);
  const mutateAsync = mutate;
  const reset = useCallback(() => mutationRef.current.reset(), []);
  return { ...state, mutate, mutateAsync, reset };
}

/** Invalidate cached queries (default cache unless one is passed). */
export function invalidateQueries(keyOrPrefix, cache = defaultQueryCache) {
  return cache.invalidateQueries(keyOrPrefix);
}

export default AuthProvider;
