// Framework-agnostic core for @spanstack/next: cookie helpers + middleware
// guard decisions. No `next` import anywhere in this package, so the logic
// is node-testable and portable.
//
// Env vars:
//   NEXT_PUBLIC_SPANSTACK_API_URL  browser-visible API base URL
//   SPANSTACK_API_URL              server-only API base URL (falls back to public)

export const ACCESS_COOKIE = 'spanstack_access_token';
export const REFRESH_COOKIE = 'spanstack_refresh_token';

export function resolveApiUrl(env = {}, { server = false } = {}) {
  if (server && env.SPANSTACK_API_URL) return env.SPANSTACK_API_URL;
  return env.NEXT_PUBLIC_SPANSTACK_API_URL ?? env.SPANSTACK_API_URL ?? '';
}

export function serializeCookie(name, value, options = {}) {
  const parts = [`${name}=${encodeURIComponent(value ?? '')}`];
  parts.push(`Path=${options.path ?? '/'}`);
  if (options.maxAge !== undefined) parts.push(`Max-Age=${options.maxAge}`);
  if (options.expires) {
    const expires = options.expires instanceof Date ? options.expires : new Date(options.expires);
    parts.push(`Expires=${expires.toUTCString()}`);
  }
  if (options.domain) parts.push(`Domain=${options.domain}`);
  parts.push(`SameSite=${options.sameSite ?? 'Lax'}`);
  if (options.httpOnly !== false) parts.push('HttpOnly');
  if (options.secure) parts.push('Secure');
  return parts.join('; ');
}

/** Set-Cookie strings for a token pair (httpOnly by default). */
export function authCookieHeaders(tokens, options = {}) {
  const headers = [];
  if (tokens?.accessToken ?? tokens?.access_token) {
    headers.push(
      serializeCookie(options.accessName ?? ACCESS_COOKIE, tokens.accessToken ?? tokens.access_token, {
        maxAge: options.accessMaxAge ?? 60 * 15,
        secure: options.secure,
        sameSite: options.sameSite,
        path: options.path,
      }),
    );
  }
  if (tokens?.refreshToken ?? tokens?.refresh_token) {
    headers.push(
      serializeCookie(options.refreshName ?? REFRESH_COOKIE, tokens.refreshToken ?? tokens.refresh_token, {
        maxAge: options.refreshMaxAge ?? 60 * 60 * 24 * 30,
        secure: options.secure,
        sameSite: options.sameSite,
        path: options.path,
      }),
    );
  }
  return headers;
}

export function clearAuthCookieHeaders(options = {}) {
  return [
    serializeCookie(options.accessName ?? ACCESS_COOKIE, '', { maxAge: 0, path: options.path }),
    serializeCookie(options.refreshName ?? REFRESH_COOKIE, '', { maxAge: 0, path: options.path }),
  ];
}

/** Parse a Cookie header string (or pass through a plain object). */
export function parseCookies(headerOrObject) {
  if (!headerOrObject) return {};
  if (typeof headerOrObject === 'object') {
    // Next cookies() store-like: { get(name) -> {value} | undefined }
    if (typeof headerOrObject.get === 'function') {
      const out = {};
      for (const name of [ACCESS_COOKIE, REFRESH_COOKIE]) {
        const entry = headerOrObject.get(name);
        if (entry) out[name] = typeof entry === 'string' ? entry : entry.value;
      }
      return out;
    }
    return { ...headerOrObject };
  }
  const cookies = {};
  for (const part of String(headerOrObject).split(';')) {
    const eq = part.indexOf('=');
    if (eq === -1) continue;
    const name = part.slice(0, eq).trim();
    if (!name) continue;
    try {
      cookies[name] = decodeURIComponent(part.slice(eq + 1).trim());
    } catch {
      cookies[name] = part.slice(eq + 1).trim();
    }
  }
  return cookies;
}

export function getAuthTokens(cookiesOrHeader, options = {}) {
  const cookies = parseCookies(cookiesOrHeader);
  return {
    accessToken: cookies[options.accessName ?? ACCESS_COOKIE] ?? null,
    refreshToken: cookies[options.refreshName ?? REFRESH_COOKIE] ?? null,
  };
}

function pathnameOf(reqLike) {
  if (typeof reqLike === 'string') return new URL(reqLike, 'http://localhost').pathname;
  if (reqLike?.nextUrl?.pathname) return reqLike.nextUrl.pathname;
  if (reqLike?.url) {
    try {
      return new URL(reqLike.url).pathname;
    } catch {
      return String(reqLike.url).split('?')[0];
    }
  }
  return reqLike?.pathname ?? reqLike?.path ?? '/';
}

function cookiesOf(reqLike) {
  if (!reqLike || typeof reqLike !== 'object') return {};
  if (reqLike.cookies) return parseCookies(reqLike.cookies);
  const headers = reqLike.headers;
  if (headers) {
    const cookieHeader =
      typeof headers.get === 'function' ? headers.get('cookie') : headers.cookie ?? headers.Cookie;
    if (cookieHeader) return parseCookies(cookieHeader);
  }
  return {};
}

/**
 * createAuthGuard({ loginPath, protectedPrefixes, publicPaths, accessName })
 * -> guard(reqLike) => { allow: true, pathname } |
 *                      { allow: false, redirect, pathname, status: 307 }
 * reqLike may be a NextRequest-shaped object ({ nextUrl, cookies, headers }),
 * a plain { url, headers } / { pathname, cookies }, or a URL string.
 * Presence of the access cookie is checked, not its validity — the API
 * remains the authority; pair with a server-side /me check for pages that
 * need certainty.
 */
export function createAuthGuard(options = {}) {
  const loginPath = options.loginPath ?? '/login';
  const protectedPrefixes = options.protectedPrefixes ?? ['/dashboard', '/account', '/settings'];
  const publicPaths = new Set(options.publicPaths ?? [loginPath, '/register', '/']);
  return function guard(reqLike) {
    const pathname = pathnameOf(reqLike);
    const isProtected =
      !publicPaths.has(pathname) &&
      protectedPrefixes.some(
        (prefix) => pathname === prefix || pathname.startsWith(`${prefix.replace(/\/$/, '')}/`),
      );
    if (!isProtected) return { allow: true, pathname };
    const { accessToken, refreshToken } = getAuthTokens(cookiesOf(reqLike), options);
    if (accessToken || refreshToken) return { allow: true, pathname };
    const redirect = `${loginPath}?next=${encodeURIComponent(pathname)}`;
    return { allow: false, redirect, pathname, status: 307 };
  };
}
