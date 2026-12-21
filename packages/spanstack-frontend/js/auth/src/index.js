// @spanstack/auth — authentication flows + observable state on @spanstack/client.
//
//   const client = createClient({ baseUrl, tokenStore: localStorageTokenStore() });
//   const auth = createAuth(client);
//   await auth.init();                       // restore session if possible
//   await auth.login({ email, password });
//   auth.subscribe((state) => render(state));
//   auth.hasRole('admin');
//
// Wire contract (Spanstack backend auth):
//   POST /api/auth/register {name,email,password} -> 201 {user, access_token,
//        refresh_token, token_type, expires_in}
//   POST /api/auth/login {email,password}         -> 200 same, 401 bad credentials
//   POST /api/auth/refresh {refresh_token}        -> 200 rotated tokens
//   POST /api/auth/logout                         -> 200 {logged_out:true}
//   GET  /api/auth/me                             -> 200 {user}
//   POST /api/auth/forgot-password {email}
//   POST /api/auth/reset-password {token,password}
//   POST /api/auth/verify-email {token}
// The client unwraps the {success,data} envelope, so methods below see
// `data` directly.
//
// createAuth wires itself into the client (unless { wireClient: false }):
// the client's refresh-on-401 handler calls the refresh endpoint through
// this module, and an unrecoverable auth failure clears the user state.

function authError(message) {
  const error = new Error(message);
  error.name = 'AuthError';
  error.status = 401;
  error.code = 'auth_error';
  return error;
}

const DEFAULT_ENDPOINTS = {
  register: '/api/auth/register',
  login: '/api/auth/login',
  refresh: '/api/auth/refresh',
  logout: '/api/auth/logout',
  me: '/api/auth/me',
  forgotPassword: '/api/auth/forgot-password',
  resetPassword: '/api/auth/reset-password',
  verifyEmail: '/api/auth/verify-email',
};

export function createAuth(client, options = {}) {
  if (!client || typeof client.post !== 'function' || !client.tokenStore) {
    throw new Error('createAuth(client) expects a client from @spanstack/client createClient().');
  }
  const endpoints = { ...DEFAULT_ENDPOINTS, ...(options.endpoints ?? {}) };
  const listeners = new Set();
  let state = { user: null, isAuthenticated: false, loading: false, initialized: false };

  function setState(patch) {
    state = { ...state, ...patch, isAuthenticated: Boolean(patch.user ?? state.user) };
    if ('user' in patch) state.isAuthenticated = Boolean(patch.user);
    const snapshot = { ...state };
    for (const listener of [...listeners]) listener(snapshot);
  }

  async function persistTokens(data) {
    if (!data || typeof data !== 'object') return;
    const accessToken = data.access_token ?? data.accessToken;
    const refreshToken = data.refresh_token ?? data.refreshToken;
    if (accessToken !== undefined || refreshToken !== undefined) {
      await client.tokenStore.setTokens({
        ...(accessToken !== undefined ? { accessToken } : {}),
        ...(refreshToken !== undefined ? { refreshToken } : {}),
      });
    }
  }

  async function refreshTokens(refreshToken) {
    const token = refreshToken ?? (await client.tokenStore.getRefreshToken());
    if (!token) throw authError('No refresh token available');
    const data = await client.post(
      endpoints.refresh,
      { refresh_token: token },
      { auth: false, skipRefresh: true, retry: false },
    );
    await persistTokens(data);
    return data;
  }

  const auth = {
    client,
    endpoints,
    getState: () => ({ ...state }),
    get user() {
      return state.user;
    },
    get isAuthenticated() {
      return state.isAuthenticated;
    },
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },

    async register(payload) {
      setState({ loading: true });
      try {
        const data = await client.post(endpoints.register, payload, {
          auth: false,
          skipRefresh: true,
        });
        await persistTokens(data);
        setState({ user: data?.user ?? null, loading: false, initialized: true });
        return data;
      } catch (error) {
        setState({ loading: false });
        throw error;
      }
    },
    async login(credentials) {
      setState({ loading: true });
      try {
        const data = await client.post(endpoints.login, credentials, {
          auth: false,
          skipRefresh: true,
        });
        await persistTokens(data);
        setState({ user: data?.user ?? null, loading: false, initialized: true });
        return data;
      } catch (error) {
        setState({ loading: false });
        throw error;
      }
    },
    /** Rotate tokens via the refresh endpoint. Resolves the token payload. */
    refresh: () => refreshTokens(),
    async me() {
      const data = await client.get(endpoints.me);
      const user = data?.user ?? data ?? null;
      setState({ user, initialized: true });
      return user;
    },
    /**
     * Restore a session on startup: with an access token, fetch /me
     * (the client refreshes + retries once on 401). With only a refresh
     * token, refresh first, then /me. Never throws for a missing/expired
     * session; resolves the user or null.
     */
    async init() {
      setState({ loading: true });
      try {
        const accessToken = await client.tokenStore.getAccessToken();
        const refreshToken = await client.tokenStore.getRefreshToken();
        if (!accessToken && !refreshToken) {
          setState({ user: null, loading: false, initialized: true });
          return null;
        }
        if (!accessToken && refreshToken) await refreshTokens(refreshToken);
        const user = await auth.me();
        setState({ loading: false, initialized: true });
        return user;
      } catch (error) {
        if (error?.status === 401) {
          await client.tokenStore.clear();
          setState({ user: null, loading: false, initialized: true });
          return null;
        }
        // Network/server trouble: keep tokens, report unauthenticated for now.
        setState({ loading: false, initialized: true });
        return null;
      }
    },
    /** Always clears local state/tokens, even if the server call fails. */
    async logout() {
      let result = { logged_out: true };
      try {
        result = (await client.post(endpoints.logout, {}, { skipRefresh: true })) ?? result;
      } catch {
        /* local logout still proceeds */
      } finally {
        await client.tokenStore.clear();
        setState({ user: null, loading: false, initialized: true });
      }
      return result;
    },
    forgotPassword(email) {
      const payload = typeof email === 'string' ? { email } : email;
      return client.post(endpoints.forgotPassword, payload, { auth: false, skipRefresh: true });
    },
    resetPassword(token, password) {
      const payload =
        token && typeof token === 'object' ? token : { token, password };
      return client.post(endpoints.resetPassword, payload, { auth: false, skipRefresh: true });
    },
    verifyEmail(token) {
      const payload = token && typeof token === 'object' ? token : { token };
      return client.post(endpoints.verifyEmail, payload, { auth: false, skipRefresh: true });
    },
    hasRole(role, user = state.user) {
      const roles = user?.roles ?? [];
      return (Array.isArray(role) ? role : [role]).some((r) => roles.includes(r));
    },
    hasPermission(permission, user = state.user) {
      const permissions = user?.permissions ?? [];
      return (Array.isArray(permission) ? permission : [permission]).some((p) =>
        permissions.includes(p),
      );
    },
  };

  if (options.wireClient !== false) {
    client.setRefreshHandler?.((refreshToken) => refreshTokens(refreshToken));
    client.setOnAuthFailure?.(() => setState({ user: null, loading: false }));
  }
  return auth;
}

export default createAuth;
