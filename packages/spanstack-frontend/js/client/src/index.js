// @spanstack/client — zero-dependency HTTP client for Spanstack backends.
//
//   const client = createClient({ baseUrl: 'http://localhost:8000' });
//   const notes = await client.get('/api/notes');       // envelope unwrapped
//   const raw = await client.get('/api/notes', { raw: true });
//
// Responses use the Spanstack envelope { success, data } /
// { success: false, error: { status, message }, errors? }. By default the
// client returns `data`; pass { raw: true } for { status, headers, body }.

import {
  AuthError,
  NetworkError,
  SpanstackError,
  TimeoutError,
  ValidationError,
  errorFromResponse,
} from './errors.js';
import { normalizeTokenStore } from './token-stores.js';
import { createEventSource, createWebSocket, resolveWebSocketUrl } from './websocket.js';

export {
  AuthError,
  NetworkError,
  SpanstackError,
  TimeoutError,
  ValidationError,
  errorFromResponse,
} from './errors.js';
export {
  cookieTokenStore,
  localStorageTokenStore,
  memoryTokenStore,
  normalizeTokenStore,
} from './token-stores.js';
export { createForm, mapValidationErrors } from './form.js';
export { createMutation, createQueryCache, hashQueryKey } from './query.js';
export { createEventSource, createWebSocket, resolveWebSocketUrl } from './websocket.js';

const IDEMPOTENT = new Set(['GET', 'HEAD', 'PUT', 'DELETE', 'OPTIONS']);
const DEFAULT_REFRESH_PATH = '/api/auth/refresh';

function joinUrl(baseUrl, path, query) {
  let url;
  if (/^https?:\/\//i.test(path)) url = path;
  else if (baseUrl) url = `${baseUrl.replace(/\/+$/, '')}${path.startsWith('/') ? path : `/${path}`}`;
  else url = path;
  if (query && typeof query === 'object') {
    const params = new URLSearchParams();
    for (const [key, value] of Object.entries(query)) {
      if (value === undefined || value === null) continue;
      if (Array.isArray(value)) for (const item of value) params.append(key, String(item));
      else params.append(key, String(value));
    }
    const qs = params.toString();
    if (qs) url += `${url.includes('?') ? '&' : '?'}${qs}`;
  }
  return url;
}

function normalizeRetry(retry) {
  if (retry === false) return { retries: 0, baseDelay: 200, maxDelay: 5000 };
  if (typeof retry === 'number') return { retries: retry, baseDelay: 200, maxDelay: 5000 };
  return {
    retries: retry?.retries ?? 2,
    baseDelay: retry?.baseDelay ?? 200,
    maxDelay: retry?.maxDelay ?? 5000,
  };
}

/**
 * createClient({
 *   baseUrl?, fetch?, tokenStore?, timeout? (ms, default 30000, 0 disables),
 *   retry? (false | number | { retries, baseDelay, maxDelay }),
 *   headers? (default headers), refresh? (async (refreshToken) => tokens),
 *   refreshPath? (default '/api/auth/refresh'), onAuthFailure?,
 *   WebSocketImpl?, EventSourceImpl?, XMLHttpRequestImpl?,
 *   sleep?, random?  (injectable for tests)
 * })
 *
 * Refresh-on-401: when an authenticated request returns 401 and a refresh
 * token exists, one shared (single-flight) refresh runs; concurrent 401s
 * wait for it, then each original request is retried once with the new
 * access token. If refresh fails, tokens are cleared, onAuthFailure(error)
 * fires, and the original 401 AuthError is thrown.
 *
 * Retry: only idempotent methods (GET/HEAD/PUT/DELETE/OPTIONS), only on
 * 5xx or network errors (never 4xx, never timeouts/aborts), exponential
 * backoff with jitter, honoring Retry-After when present.
 */
export function createClient(options = {}) {
  const baseUrl = options.baseUrl ?? '';
  const fetchImpl = options.fetch ?? globalThis.fetch;
  if (typeof fetchImpl !== 'function') {
    throw new Error('No fetch implementation available; pass { fetch } to createClient.');
  }
  const tokenStore = normalizeTokenStore(options.tokenStore);
  const defaultTimeout = options.timeout ?? 30000;
  const defaultRetry = normalizeRetry(options.retry);
  const defaultHeaders = { ...(options.headers ?? {}) };
  const sleep = options.sleep ?? ((ms) => new Promise((resolve) => setTimeout(resolve, ms)));
  const random = options.random ?? Math.random;
  let refreshHandler = typeof options.refresh === 'function' ? options.refresh : null;
  const refreshPath = options.refreshPath ?? DEFAULT_REFRESH_PATH;
  let onAuthFailure = typeof options.onAuthFailure === 'function' ? options.onAuthFailure : null;
  let refreshPromise = null;

  async function runRefresh() {
    if (refreshPromise) return refreshPromise;
    refreshPromise = (async () => {
      const refreshToken = await tokenStore.getRefreshToken();
      if (!refreshToken) throw new AuthError('No refresh token available');
      let tokens;
      if (refreshHandler) {
        tokens = await refreshHandler(refreshToken);
      } else {
        tokens = await rawRequest('POST', refreshPath, {
          body: { refresh_token: refreshToken },
          auth: false,
          skipRefresh: true,
          retry: false,
        });
      }
      const accessToken = tokens?.accessToken ?? tokens?.access_token ?? null;
      const nextRefresh = tokens?.refreshToken ?? tokens?.refresh_token ?? refreshToken;
      if (!accessToken) throw new AuthError('Refresh response did not include an access token');
      await tokenStore.setTokens({ accessToken, refreshToken: nextRefresh });
      return accessToken;
    })();
    try {
      return await refreshPromise;
    } finally {
      refreshPromise = null;
    }
  }

  async function performFetch(method, path, opts) {
    const url = joinUrl(baseUrl, path, opts.query ?? opts.params);
    const headers = { Accept: 'application/json', ...defaultHeaders, ...(opts.headers ?? {}) };
    let body;
    if (opts.body !== undefined && opts.body !== null) {
      if (
        typeof FormData !== 'undefined' && opts.body instanceof FormData ||
        typeof Blob !== 'undefined' && opts.body instanceof Blob ||
        typeof opts.body === 'string' ||
        opts.body instanceof ArrayBuffer ||
        ArrayBuffer.isView?.(opts.body)
      ) {
        body = opts.body;
      } else {
        body = JSON.stringify(opts.body);
        if (!Object.keys(headers).some((k) => k.toLowerCase() === 'content-type')) {
          headers['Content-Type'] = 'application/json';
        }
      }
    }
    if (opts.auth !== false) {
      const accessToken = await tokenStore.getAccessToken();
      if (accessToken && !Object.keys(headers).some((k) => k.toLowerCase() === 'authorization')) {
        headers.Authorization = `Bearer ${accessToken}`;
      }
    }

    const timeout = opts.timeout ?? defaultTimeout;
    const controller = new AbortController();
    let timedOut = false;
    let timer = null;
    const callerSignal = opts.signal ?? null;
    const onCallerAbort = () => controller.abort(callerSignal.reason);
    if (callerSignal) {
      if (callerSignal.aborted) {
        const abortError = new SpanstackError('Request aborted by caller', { code: 'aborted' });
        abortError.name = 'AbortError';
        throw abortError;
      }
      callerSignal.addEventListener('abort', onCallerAbort, { once: true });
    }
    if (timeout > 0) {
      timer = setTimeout(() => {
        timedOut = true;
        controller.abort();
      }, timeout);
    }
    let response;
    try {
      response = await fetchImpl(url, {
        method,
        headers,
        body,
        signal: controller.signal,
        credentials: opts.credentials,
      });
    } catch (error) {
      if (timedOut) {
        throw new TimeoutError(`Request to ${path} timed out after ${timeout}ms`, {
          timeout,
          cause: error,
        });
      }
      if (callerSignal?.aborted) {
        const abortError = new SpanstackError('Request aborted by caller', { code: 'aborted' });
        abortError.name = 'AbortError';
        abortError.cause = error;
        throw abortError;
      }
      if (error?.name === 'AbortError') throw error;
      throw new NetworkError(`Network request to ${path} failed: ${error?.message ?? error}`, {
        cause: error,
      });
    } finally {
      if (timer !== null) clearTimeout(timer);
      callerSignal?.removeEventListener?.('abort', onCallerAbort);
    }

    const text = typeof response.text === 'function' ? await response.text() : '';
    let parsed = null;
    if (text) {
      try {
        parsed = JSON.parse(text);
      } catch {
        parsed = text;
      }
    }
    const responseHeaders = {};
    response.headers?.forEach?.((value, key) => {
      responseHeaders[key.toLowerCase()] = value;
    });
    if (response.status >= 200 && response.status < 300) {
      if (opts.raw) return { status: response.status, headers: responseHeaders, body: parsed };
      if (parsed && typeof parsed === 'object' && 'success' in parsed) {
        return parsed.success ? parsed.data : parsed;
      }
      return parsed;
    }
    const error = errorFromResponse(response.status, parsed);
    error.headers = responseHeaders;
    throw error;
  }

  async function rawRequest(method, path, opts = {}) {
    const retryConfig = normalizeRetry(opts.retry === undefined ? defaultRetry : opts.retry);
    const mayRetry = IDEMPOTENT.has(method) && retryConfig.retries > 0;
    let attempt = 0;
    for (;;) {
      try {
        return await performFetch(method, path, opts);
      } catch (error) {
        const retryable =
          mayRetry &&
          attempt < retryConfig.retries &&
          (error instanceof NetworkError ||
            (error instanceof SpanstackError && error.status >= 500 && error.status < 600));
        if (!retryable) throw error;
        attempt += 1;
        const retryAfter = Number(error.headers?.['retry-after']);
        const backoff = Math.min(
          retryConfig.maxDelay,
          retryConfig.baseDelay * 2 ** (attempt - 1),
        );
        const delay =
          Number.isFinite(retryAfter) && retryAfter > 0
            ? Math.min(retryConfig.maxDelay, retryAfter * 1000)
            : backoff + random() * retryConfig.baseDelay;
        await sleep(delay);
      }
    }
  }

  async function request(method, path, opts = {}) {
    const normalizedMethod = String(method).toUpperCase();
    try {
      return await rawRequest(normalizedMethod, path, opts);
    } catch (error) {
      const canRefresh =
        error instanceof AuthError &&
        opts.auth !== false &&
        !opts.skipRefresh &&
        !opts._refreshed &&
        path !== refreshPath;
      if (!canRefresh) throw error;
      const refreshToken = await tokenStore.getRefreshToken();
      if (!refreshToken) throw error;
      try {
        await runRefresh();
      } catch (refreshError) {
        await tokenStore.clear();
        onAuthFailure?.(refreshError);
        throw error;
      }
      return rawRequest(normalizedMethod, path, { ...opts, _refreshed: true });
    }
  }

  /**
   * upload(path, file, { fields?, fieldName?, method?, onProgress?, ... })
   * Sends multipart/form-data. Upload progress needs XMLHttpRequest:
   * when onProgress is given and an XHR implementation is available it
   * is used; otherwise this falls back to fetch and onProgress is not
   * called (fetch has no upload-progress events). The XHR path does not
   * do refresh-on-401 or retries.
   */
  async function upload(path, file, opts = {}) {
    const formData = new FormData();
    for (const [key, value] of Object.entries(opts.fields ?? {})) {
      if (Array.isArray(value)) for (const item of value) formData.append(key, item);
      else if (value !== undefined && value !== null) formData.append(key, value);
    }
    if (file !== undefined && file !== null) {
      if (opts.filename) formData.append(opts.fieldName ?? 'file', file, opts.filename);
      else formData.append(opts.fieldName ?? 'file', file);
    }
    const XHR = opts.XMLHttpRequestImpl ?? options.XMLHttpRequestImpl ?? globalThis.XMLHttpRequest;
    if (typeof opts.onProgress === 'function' && typeof XHR === 'function') {
      const accessToken = opts.auth === false ? null : await tokenStore.getAccessToken();
      return new Promise((resolve, reject) => {
        const xhr = new XHR();
        xhr.open(opts.method ?? 'POST', joinUrl(baseUrl, path, opts.query ?? opts.params));
        xhr.setRequestHeader?.('Accept', 'application/json');
        if (accessToken) xhr.setRequestHeader?.('Authorization', `Bearer ${accessToken}`);
        for (const [key, value] of Object.entries({ ...defaultHeaders, ...(opts.headers ?? {}) })) {
          xhr.setRequestHeader?.(key, value);
        }
        if (xhr.upload) {
          xhr.upload.onprogress = (event) => {
            opts.onProgress({
              loaded: event.loaded,
              total: event.total,
              lengthComputable: Boolean(event.lengthComputable),
              percent: event.lengthComputable && event.total ? event.loaded / event.total : null,
            });
          };
        }
        xhr.onload = () => {
          let parsed = null;
          try {
            parsed = xhr.responseText ? JSON.parse(xhr.responseText) : null;
          } catch {
            parsed = xhr.responseText;
          }
          if (xhr.status >= 200 && xhr.status < 300) {
            if (opts.raw) resolve({ status: xhr.status, headers: {}, body: parsed });
            else if (parsed && typeof parsed === 'object' && 'success' in parsed)
              resolve(parsed.success ? parsed.data : parsed);
            else resolve(parsed);
          } else {
            reject(errorFromResponse(xhr.status, parsed));
          }
        };
        xhr.onerror = () => reject(new NetworkError(`Upload to ${path} failed`));
        xhr.ontimeout = () =>
          reject(new TimeoutError(`Upload to ${path} timed out`, { timeout: opts.timeout ?? defaultTimeout }));
        const timeout = opts.timeout ?? defaultTimeout;
        if (timeout > 0 && 'timeout' in xhr) xhr.timeout = timeout;
        xhr.send(formData);
      });
    }
    return request(opts.method ?? 'POST', path, { ...opts, body: formData });
  }

  const client = {
    baseUrl,
    tokenStore,
    request,
    get: (path, opts) => request('GET', path, opts),
    post: (path, body, opts) => request('POST', path, { ...opts, body }),
    put: (path, body, opts) => request('PUT', path, { ...opts, body }),
    patch: (path, body, opts) => request('PATCH', path, { ...opts, body }),
    delete: (path, opts) => request('DELETE', path, opts),
    head: (path, opts) => request('HEAD', path, opts),
    upload,
    /** Force a token refresh now (single-flight). Resolves the access token. */
    refresh: () => runRefresh(),
    setRefreshHandler(handler) {
      refreshHandler = handler;
    },
    setOnAuthFailure(handler) {
      onAuthFailure = handler;
    },
    websocket(path, wsOptions = {}) {
      return createWebSocket(resolveWebSocketUrl(baseUrl, path), {
        WebSocketImpl: options.WebSocketImpl,
        ...wsOptions,
      });
    },
    events(path, sseOptions = {}) {
      const url = /^https?:\/\//i.test(path)
        ? path
        : `${baseUrl.replace(/\/+$/, '')}${path.startsWith('/') ? path : `/${path}`}`;
      return createEventSource(url, { EventSourceImpl: options.EventSourceImpl, ...sseOptions });
    },
  };
  return client;
}

export default createClient;
