// Framework-free query cache: the testable core behind useQuery/useMutation
// in @spanstack/react and @spanstack/vue. No framework imports.

export function hashQueryKey(key) {
  if (typeof key === 'string') return key;
  return JSON.stringify(key, (_k, value) => {
    if (value && typeof value === 'object' && !Array.isArray(value)) {
      return Object.fromEntries(Object.entries(value).sort(([a], [b]) => a.localeCompare(b)));
    }
    return value;
  });
}

/**
 * createQueryCache({ staleTime?, now? })
 * - fetchQuery(key, fetcher, { staleTime, force }): dedupes in-flight
 *   requests, serves fresh-enough cached data without refetching.
 * - getQueryData / setQueryData
 * - invalidateQueries(keyOrPrefix?): marks matching entries stale and
 *   notifies subscribers; no argument invalidates everything. A string
 *   argument matches that key and keys starting with it; an array matches
 *   entries whose key array starts with it.
 * - subscribe(key, listener) -> unsubscribe; listener(entry) on change.
 * Entry shape: { key, data, error, status: 'idle'|'loading'|'success'|'error',
 *                updatedAt, isStale }
 */
export function createQueryCache(options = {}) {
  const defaultStaleTime = options.staleTime ?? 0;
  const now = options.now ?? (() => Date.now());
  const entries = new Map(); // hash -> entry
  const listeners = new Map(); // hash -> Set<fn>

  function ensure(key) {
    const hash = hashQueryKey(key);
    let entry = entries.get(hash);
    if (!entry) {
      entry = {
        key,
        hash,
        data: undefined,
        error: null,
        status: 'idle',
        updatedAt: 0,
        invalidated: true,
        promise: null,
      };
      entries.set(hash, entry);
    }
    return entry;
  }
  function snapshot(entry) {
    return {
      key: entry.key,
      data: entry.data,
      error: entry.error,
      status: entry.status,
      updatedAt: entry.updatedAt,
      isStale: entry.invalidated || now() - entry.updatedAt > defaultStaleTime,
      isLoading: entry.status === 'loading',
    };
  }
  function notify(entry) {
    const set = listeners.get(entry.hash);
    if (!set) return;
    const snap = snapshot(entry);
    for (const listener of [...set]) listener(snap);
  }

  const cache = {
    async fetchQuery(key, fetcher, fetchOptions = {}) {
      const entry = ensure(key);
      const staleTime = fetchOptions.staleTime ?? defaultStaleTime;
      const fresh =
        entry.status === 'success' &&
        !entry.invalidated &&
        now() - entry.updatedAt <= staleTime;
      if (fresh && !fetchOptions.force) return entry.data;
      if (entry.promise && !fetchOptions.force) return entry.promise;
      entry.status = entry.data !== undefined ? entry.status : 'loading';
      notify(entry);
      entry.promise = (async () => {
        try {
          const data = await fetcher();
          entry.data = data;
          entry.error = null;
          entry.status = 'success';
          entry.updatedAt = now();
          entry.invalidated = false;
          return data;
        } catch (error) {
          entry.error = error;
          entry.status = 'error';
          throw error;
        } finally {
          entry.promise = null;
          notify(entry);
        }
      })();
      return entry.promise;
    },
    getQueryData(key) {
      return entries.get(hashQueryKey(key))?.data;
    },
    getEntry(key) {
      const entry = entries.get(hashQueryKey(key));
      return entry ? snapshot(entry) : undefined;
    },
    setQueryData(key, dataOrUpdater) {
      const entry = ensure(key);
      entry.data =
        typeof dataOrUpdater === 'function' ? dataOrUpdater(entry.data) : dataOrUpdater;
      entry.error = null;
      entry.status = 'success';
      entry.updatedAt = now();
      entry.invalidated = false;
      notify(entry);
      return entry.data;
    },
    invalidateQueries(keyOrPrefix) {
      let count = 0;
      for (const entry of entries.values()) {
        if (keyOrPrefix === undefined || matchesPrefix(entry.key, keyOrPrefix)) {
          entry.invalidated = true;
          count += 1;
          notify(entry);
        }
      }
      return count;
    },
    removeQueries(keyOrPrefix) {
      let count = 0;
      for (const entry of [...entries.values()]) {
        if (keyOrPrefix === undefined || matchesPrefix(entry.key, keyOrPrefix)) {
          entries.delete(entry.hash);
          count += 1;
        }
      }
      return count;
    },
    subscribe(key, listener) {
      const hash = hashQueryKey(key);
      ensure(key);
      if (!listeners.has(hash)) listeners.set(hash, new Set());
      listeners.get(hash).add(listener);
      return () => listeners.get(hash)?.delete(listener);
    },
    clear() {
      entries.clear();
    },
    get size() {
      return entries.size;
    },
  };
  return cache;
}

function matchesPrefix(key, prefix) {
  if (typeof prefix === 'string') {
    if (typeof key === 'string') return key === prefix || key.startsWith(prefix);
    return Array.isArray(key) && key[0] === prefix;
  }
  if (Array.isArray(prefix)) {
    if (!Array.isArray(key)) return hashQueryKey(key) === hashQueryKey(prefix);
    return prefix.every((part, i) => hashQueryKey(key[i]) === hashQueryKey(part));
  }
  return hashQueryKey(key) === hashQueryKey(prefix);
}

/**
 * Framework-free mutation core behind useMutation.
 * createMutation({ mutationFn, onSuccess, onError, onSettled, invalidate })
 * state: { status: 'idle'|'pending'|'success'|'error', data, error, variables }
 * `invalidate` may be a key/prefix or array of them, applied to
 * options.queryCache on success.
 */
export function createMutation(options = {}) {
  const listeners = new Set();
  const mutation = {
    status: 'idle',
    data: undefined,
    error: null,
    variables: undefined,
    get isPending() {
      return mutation.status === 'pending';
    },
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    getState() {
      return {
        status: mutation.status,
        data: mutation.data,
        error: mutation.error,
        variables: mutation.variables,
        isPending: mutation.status === 'pending',
      };
    },
    async mutate(variables) {
      mutation.status = 'pending';
      mutation.variables = variables;
      mutation.error = null;
      emit();
      try {
        const data = await options.mutationFn(variables);
        mutation.status = 'success';
        mutation.data = data;
        if (options.queryCache && options.invalidate !== undefined) {
          const keys = Array.isArray(options.invalidate) && !isQueryKeyArray(options.invalidate)
            ? options.invalidate
            : [options.invalidate];
          for (const key of keys) options.queryCache.invalidateQueries(key);
        }
        await options.onSuccess?.(data, variables);
        await options.onSettled?.(data, null, variables);
        emit();
        return data;
      } catch (error) {
        mutation.status = 'error';
        mutation.error = error;
        await options.onError?.(error, variables);
        await options.onSettled?.(undefined, error, variables);
        emit();
        throw error;
      }
    },
    reset() {
      mutation.status = 'idle';
      mutation.data = undefined;
      mutation.error = null;
      mutation.variables = undefined;
      emit();
    },
  };
  function emit() {
    const state = mutation.getState();
    for (const listener of [...listeners]) listener(state);
  }
  return mutation;
}

function isQueryKeyArray(value) {
  // A single array key like ['notes', 1] vs a list of keys [['notes'], ['profile']].
  return value.length > 0 && value.every((part) => !Array.isArray(part));
}
