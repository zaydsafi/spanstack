# @spanstack/next

> **Unpublished.** The `@spanstack` npm scope has **not** been verified or
> claimed, and these packages are not on npm. Use them via `file:`
> references to this repository (see `../README.md`) until publishing is
> sorted out. Version `0.17.0-alpha`.

No `next` import: you pass cookie/header accessors in, so the guard and
cookie logic stay framework-agnostic and node-testable.

```ts
// Browser (client component): NEXT_PUBLIC_SPANSTACK_API_URL
import { createBrowserClient } from '@spanstack/next';
const client = createBrowserClient();

// Server (route handler / RSC): SPANSTACK_API_URL, per-request client
import { cookies, headers } from 'next/headers';
import { createServerClient } from '@spanstack/next';
const serverClient = createServerClient({ cookies: await cookies(), headers: await headers() });
const me = await serverClient.get('/api/auth/me');

// middleware.ts
import { NextResponse } from 'next/server';
import { createMiddleware } from '@spanstack/next';
const guard = createMiddleware({ protectedPrefixes: ['/dashboard'], loginPath: '/login' });
export function middleware(req) {
  const decision = guard(req);
  if (!decision.allow) return NextResponse.redirect(new URL(decision.redirect, req.url));
  return NextResponse.next();
}
```

Also: `serializeCookie`, `parseCookies`, `authCookieHeaders` /
`clearAuthCookieHeaders` (httpOnly Set-Cookie strings for route handlers
that proxy login/refresh), `getAuthTokens`, `resolveApiUrl`,
`createAuthGuard`. Env vars: `NEXT_PUBLIC_SPANSTACK_API_URL` (browser),
`SPANSTACK_API_URL` (server). The guard checks cookie *presence*, not
validity — the API remains the authority.
