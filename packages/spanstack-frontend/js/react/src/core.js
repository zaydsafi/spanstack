// Framework-free core for @spanstack/react: no React import, node-testable.
// The query cache itself lives in @spanstack/client (createQueryCache) and is
// re-exported from the package index; this module holds the small pieces
// of hook logic that do not need React primitives.

/**
 * Subscribe an auth store to a React-style setState, returning the
 * unsubscribe function. Kept here so the wiring is testable without React.
 */
export function bindAuthState(auth, setState) {
  setState(auth.getState());
  return auth.subscribe(setState);
}

/** Normalize useQuery arguments: (key, fetcher, options?) or one object. */
export function normalizeQueryArgs(keyOrOptions, fetcher, options) {
  if (keyOrOptions && typeof keyOrOptions === 'object' && !Array.isArray(keyOrOptions) &&
      ('queryKey' in keyOrOptions || 'queryFn' in keyOrOptions)) {
    return {
      key: keyOrOptions.queryKey,
      fetcher: keyOrOptions.queryFn,
      options: keyOrOptions,
    };
  }
  return { key: keyOrOptions, fetcher, options: options ?? {} };
}

/** Shape a cache entry snapshot into the useQuery return value. */
export function queryResult(entry, refetch) {
  return {
    data: entry?.data,
    error: entry?.error ?? null,
    status: entry?.status ?? 'idle',
    isLoading: entry?.status === 'loading' || entry?.status === 'idle',
    isError: entry?.status === 'error',
    isSuccess: entry?.status === 'success',
    isStale: entry?.isStale ?? true,
    refetch,
  };
}
