// @spanstack/next — Next.js helpers for Spanstack without importing `next`.
//
// Browser (client components):
//   const client = createBrowserClient();          // NEXT_PUBLIC_SPANSTACK_API_URL
// Server (route handlers / server components): pass cookie/header accessors
// from next/headers yourself, keeping this package framework-agnostic:
//   import { cookies, headers } from 'next/headers';
//   const client = createServerClient({ cookies: await cookies(), headers: await headers() });
//   const me = await client.get('/api/auth/me');
// Middleware (middleware.ts):
//   export const middleware = createMiddleware({ protectedPrefixes: ['/dashboard'] });
//   // adapt the decision: if (!decision.allow) return NextResponse.redirect(...)
//   // createMiddleware returns the decision; see README for the 3-line adapter.

import { createClient, memoryTokenStore } from '@spanstack/client';
import {
  ACCESS_COOKIE,
  REFRESH_COOKIE,
  authCookieHeaders,
  clearAuthCookieHeaders,
  createAuthGuard,
  getAuthTokens,
  parseCookies,
  resolveApiUrl,
  serializeCookie,
} from './core.js';

export {
  ACCESS_COOKIE,
  REFRESH_COOKIE,
  authCookieHeaders,
  clearAuthCookieHeaders,
  createAuthGuard,
  getAuthTokens,
  parseCookies,
  resolveApiUrl,
  serializeCookie,
} from './core.js';

function envOf(options) {
  return options.env ?? (typeof process !== 'undefined' ? process.env : {});
}

/** Browser client: localStorage tokens by default via @spanstack/client options. */
export function createBrowserClient(options = {}) {
  return createClient({
    baseUrl: options.baseUrl ?? resolveApiUrl(envOf(options)),
    ...options,
  });
}

/**
 * Server client. `cookies` may be a Cookie header string, a plain object,
 * or a Next cookies() store ({ get(name) }). The access token (if any) is
 * sent as Bearer; `headers` (Headers-like or plain object) are forwarded
 * for cookie-based backends. Tokens are held in memory per request —
 * create one client per request, never share across users.
 */
export function createServerClient(options = {}) {
  const tokens = getAuthTokens(options.cookies ?? options.cookieHeader, options);
  const forwarded = {};
  const headers = options.headers;
  if (headers) {
    const cookieHeader =
      typeof headers.get === 'function' ? headers.get('cookie') : headers.cookie ?? headers.Cookie;
    if (cookieHeader) forwarded.Cookie = cookieHeader;
  }
  const tokenStore = memoryTokenStore(tokens);
  return createClient({
    baseUrl: options.baseUrl ?? resolveApiUrl(envOf(options), { server: true }),
    fetch: options.fetch,
    timeout: options.timeout,
    retry: options.retry,
    tokenStore,
    headers: { ...forwarded, ...(options.forwardHeaders ?? {}) },
  });
}

/**
 * Middleware guard factory: returns (req) => decision, where decision is
 * { allow: true } or { allow: false, redirect, status }. Adapt to
 * NextResponse in your middleware.ts (see README).
 */
export function createMiddleware(options = {}) {
  const guard = createAuthGuard(options);
  return function middleware(req) {
    return guard(req);
  };
}

export default createBrowserClient;
