// Pluggable token stores for @spanstack/client.
//
// A token store is any object implementing:
//   getAccessToken(): string | null        (may return a Promise)
//   getRefreshToken(): string | null       (may return a Promise)
//   setTokens({ accessToken, refreshToken }): void
//   clear(): void
// The bundled stores also expose get()/set() aliases returning/accepting
// { accessToken, refreshToken }. The client accepts either shape.

function withAliases(store) {
  store.get = () => ({
    accessToken: store.getAccessToken(),
    refreshToken: store.getRefreshToken(),
  });
  store.set = (tokens) => store.setTokens(tokens ?? {});
  return store;
}

/** In-memory store. Default; safest option (nothing persisted). */
export function memoryTokenStore(initial = {}) {
  let accessToken = initial.accessToken ?? null;
  let refreshToken = initial.refreshToken ?? null;
  return withAliases({
    getAccessToken: () => accessToken,
    getRefreshToken: () => refreshToken,
    setTokens(tokens = {}) {
      if ('accessToken' in tokens) accessToken = tokens.accessToken ?? null;
      if ('refreshToken' in tokens) refreshToken = tokens.refreshToken ?? null;
    },
    clear() {
      accessToken = null;
      refreshToken = null;
    },
  });
}

/**
 * localStorage-backed store. Guarded: with no window/localStorage (SSR,
 * Node, privacy mode throwing on access) it silently falls back to memory.
 * Note: tokens in localStorage are readable by any script on the origin
 * (XSS exposure). Prefer memory + refresh rotation, or httpOnly cookies
 * set by the server, for sensitive apps.
 */
export function localStorageTokenStore(options = {}) {
  const prefix = options.prefix ?? 'spanstack:';
  const accessKey = options.accessKey ?? `${prefix}access_token`;
  const refreshKey = options.refreshKey ?? `${prefix}refresh_token`;
  let storage = options.storage ?? null;
  if (!storage) {
    try {
      storage = typeof globalThis !== 'undefined' ? globalThis.localStorage ?? null : null;
      // Probe: some environments expose localStorage but throw on use.
      if (storage) {
        const probe = `${prefix}__probe__`;
        storage.setItem(probe, '1');
        storage.removeItem(probe);
      }
    } catch {
      storage = null;
    }
  }
  if (!storage) return memoryTokenStore();
  const read = (key) => {
    try {
      return storage.getItem(key);
    } catch {
      return null;
    }
  };
  const write = (key, value) => {
    try {
      if (value == null) storage.removeItem(key);
      else storage.setItem(key, value);
    } catch {
      /* storage full / blocked: token simply is not persisted */
    }
  };
  return withAliases({
    getAccessToken: () => read(accessKey),
    getRefreshToken: () => read(refreshKey),
    setTokens(tokens = {}) {
      if ('accessToken' in tokens) write(accessKey, tokens.accessToken ?? null);
      if ('refreshToken' in tokens) write(refreshKey, tokens.refreshToken ?? null);
    },
    clear() {
      write(accessKey, null);
      write(refreshKey, null);
    },
  });
}

/**
 * document.cookie-backed store.
 *
 * LIMITATION: cookies written from JavaScript can never be httpOnly, so
 * this offers no XSS protection over localStorage. Its only advantage is
 * that the cookies also travel with same-origin requests / SSR reads.
 * For real httpOnly cookies the server must set them (see @spanstack/next
 * cookie helpers); then use a memory store for the access token and let
 * the refresh cookie do its work server-side.
 */
export function cookieTokenStore(options = {}) {
  const accessName = options.accessName ?? 'spanstack_access_token';
  const refreshName = options.refreshName ?? 'spanstack_refresh_token';
  const path = options.path ?? '/';
  const maxAge = options.maxAge ?? 60 * 60 * 24 * 30;
  const sameSite = options.sameSite ?? 'Lax';
  const secure = options.secure ?? false;
  const doc = options.document ?? (typeof document !== 'undefined' ? document : null);
  if (!doc) return memoryTokenStore();
  const read = (name) => {
    const match = new RegExp(`(?:^|;\\s*)${name}=([^;]*)`).exec(doc.cookie ?? '');
    return match ? decodeURIComponent(match[1]) : null;
  };
  const write = (name, value) => {
    const parts = [`${name}=${value == null ? '' : encodeURIComponent(value)}`, `Path=${path}`];
    parts.push(`Max-Age=${value == null ? 0 : maxAge}`);
    parts.push(`SameSite=${sameSite}`);
    if (secure) parts.push('Secure');
    doc.cookie = parts.join('; ');
  };
  return withAliases({
    getAccessToken: () => read(accessName),
    getRefreshToken: () => read(refreshName),
    setTokens(tokens = {}) {
      if ('accessToken' in tokens) write(accessName, tokens.accessToken ?? null);
      if ('refreshToken' in tokens) write(refreshName, tokens.refreshToken ?? null);
    },
    clear() {
      write(accessName, null);
      write(refreshName, null);
    },
  });
}

/** Normalize any accepted token-store shape for internal client use. */
export function normalizeTokenStore(store) {
  if (!store) return memoryTokenStore();
  const read = async (specific, key) => {
    if (typeof store[specific] === 'function') return (await store[specific]()) ?? null;
    if (typeof store.get === 'function') {
      const all = await store.get();
      return all?.[key] ?? null;
    }
    return null;
  };
  return {
    raw: store,
    getAccessToken: () => read('getAccessToken', 'accessToken'),
    getRefreshToken: () => read('getRefreshToken', 'refreshToken'),
    async setTokens(tokens) {
      if (typeof store.setTokens === 'function') await store.setTokens(tokens);
      else if (typeof store.set === 'function') await store.set(tokens);
    },
    async clear() {
      if (typeof store.clear === 'function') await store.clear();
      else if (typeof store.setTokens === 'function')
        await store.setTokens({ accessToken: null, refreshToken: null });
      else if (typeof store.set === 'function')
        await store.set({ accessToken: null, refreshToken: null });
    },
  };
}
