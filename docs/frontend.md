# Spanstack Frontend (Milestone 5)

Full-stack frontend support: JS SDKs, framework adapters, project
generators, a styling manager, a unified dev server, and OpenAPI /
typed-client generation. The Python side lives in
`packages/spanstack-frontend` (`spanstack_frontend`); the JavaScript SDKs live in
`packages/spanstack-frontend/js/`.

> **Unpublished packages.** The `@spanstack` npm scope has **not** been
> verified or claimed, and `@spanstack/*` packages are not on npm. Reference
> them with `file:` paths into this repository (the examples and the
> generators do exactly that) until publishing is sorted out. JS package
> version: `0.19.0-alpha`. Trademark clearance still required;
> Spanstack was availability-checked 2026-12-21, not cleared.

## Compatibility matrix

"SDK + template" means a JS SDK package and a generator template exist.
Tested level is stated honestly: SDK framework-free cores are covered by
node tests (`node --test packages/spanstack-frontend/js/tests/*.test.js`);
Generated React/Next/Vue/Nuxt apps were npm-installed, typechecked,
built and HTTP-smoke-served in a 2026-12-21 hardening pass (React
19.3.1/Vite 8.4.5, Vue 3.5.48, Next 16.5.3, Nuxt 4.7.1, TypeScript
6.0.3 — TS 7 blocked by vue-tsc/@volar). A Frontend CI workflow
(`.github/workflows/frontend.yml`, matrix react/vue/next/nuxt/sdk via
`scripts/ci-frontend.sh`) now generates each template, npm-installs,
typechecks and builds it, and runs the JS SDK suite with
react/vue/jsdom installed so the render tests really run — workflow
added 2026-12-21, **first run green** (run 50798652370; all five legs pass
locally). React hooks/Vue composables have real render tests (jsdom)
that skip when frameworks are absent locally.

| Framework | Support | Tested level |
| --- | --- | --- |
| Vanilla (no framework) | SDK (`@spanstack/client` + `@spanstack/auth`) + generator template + zero-install example | SDK cores node-tested; example backend contract-tested via TestClient; browser UI manual |
| React | SDK (`@spanstack/react`) + generator template + example | TESTED-BUILT 2026-12-21; hook render tests pass with React+jsdom installed |
| Next.js | SDK (`@spanstack/next`) + generator template | TESTED-BUILT 2026-12-21 (Next 16 build + start smoke); Frontend CI green 2026-12-21 (run 50798652370, all 5 legs) |
| Vue 3 | SDK (`@spanstack/vue`) + generator template + example | TESTED-BUILT 2026-12-21; composable render tests pass with Vue+jsdom |
| Nuxt | SDK (`@spanstack/nuxt`) + generator template | TESTED-BUILT 2026-12-21 (Nuxt 4 build+typecheck+preview smoke); Frontend CI green 2026-12-21 (run 50798652370, all 5 legs) |
| Angular | PLANNED (adapter registry only) | — |
| Svelte | PLANNED (adapter registry only) | — |
| SvelteKit | PLANNED (adapter registry only) | — |
| Solid | PLANNED (adapter registry only) | — |
| Astro | PLANNED (adapter registry only) | — |
| Remix | PLANNED (adapter registry only) | — |
| Qwik | PLANNED (adapter registry only) | — |
| HTMX | PLANNED (adapter registry only) | — |
| Alpine.js | PLANNED (registry only) | — |
| Stimulus | PLANNED (registry only) | — |
| jQuery | PLANNED (registry only) | — |
| Web Components | PLANNED (registry only) | — |
| Ember | PLANNED (adapter registry only) | — |
| Preact | PLANNED (adapter registry only) | — |
| Lit | PLANNED (adapter registry only) | — |
| Marko | PLANNED (registry only) | — |
| Fresh | PLANNED (registry only) | — |
| Analog | PLANNED (registry only) | — |
| Redwood | PLANNED (registry only) | — |
| Gatsby | PLANNED (registry only) | — |
| TanStack (Start/Router) | PLANNED (registry only) | — |

PLANNED entries exist so detection/registry code has a stable vocabulary;
they have no SDK, no template, and no support promise. The live registry
is `spanstack_frontend.adapters` (`compatibility_matrix()`, also
`spanstack frontend matrix`).

## JS SDKs

All packages are zero-dependency plain ESM with hand-written `.d.ts`
typings, `sideEffects: false`, and the same layout
(`package.json`, `src/index.js`, optional `src/core.js`, `index.d.ts`,
`README.md`). Inter-package dependencies are peer dependencies — list
every package you use.

```jsonc
// your app's package.json (adjust the relative path)
{
  "dependencies": {
    "@spanstack/client": "file:../../packages/spanstack-frontend/js/client",
    "@spanstack/auth": "file:../../packages/spanstack-frontend/js/auth",
    "@spanstack/react": "file:../../packages/spanstack-frontend/js/react"
  }
}
```

### @spanstack/client

```js
import { createClient, localStorageTokenStore } from '@spanstack/client';

const client = createClient({
  baseUrl: 'http://localhost:8000',          // '' = same origin
  tokenStore: localStorageTokenStore(),      // default: memoryTokenStore()
  timeout: 30000,                            // ms; 0 disables
  retry: { retries: 2, baseDelay: 200 },     // or false / a number
});
const notes = await client.get('/api/notes');                 // envelope data
const raw = await client.get('/api/notes', { raw: true });    // {status, headers, body}
await client.post('/api/notes', { title: 'Hi' });
await client.get('/api/notes', { query: { page: 2, tag: ['a', 'b'] } });
await client.upload('/api/files', file, { fields: { title: 'x' }, onProgress });
```

- **Envelope**: returns `data` from `{success:true,data}`. Errors throw
  typed errors: `ValidationError` (422, `.fields = {field:[messages]}`),
  `AuthError` (401), `SpanstackError` (other HTTP), `NetworkError`,
  `TimeoutError`.
- **Refresh-on-401**: Bearer token injected from the token store; on 401 a
  single shared (single-flight) refresh runs — concurrent 401s queue on
  it — then each request retries once. Refresh failure clears tokens and
  calls `onAuthFailure`. Use `{ auth: false }` for login/register calls.
  The refresh function is configurable (`refresh`, `refreshPath`);
  `@spanstack/auth` wires its own handler automatically.
- **Retry**: idempotent methods only (GET/HEAD/PUT/DELETE/OPTIONS), on
  5xx/network errors only (never 4xx, timeouts, or aborts), exponential
  backoff + jitter, `Retry-After` honored.
- **Timeout/abort**: per-client or per-request `timeout`, merged with a
  caller `AbortSignal`.
- **Upload**: `upload(path, file, {fields, fieldName, onProgress})` sends
  multipart `FormData`. Progress requires `XMLHttpRequest` (used
  automatically when `onProgress` is given and XHR exists); `fetch` has no
  upload-progress events, so on the fetch path `onProgress` is not called.
  The XHR path does not do refresh-on-401 or retries.
- **Token stores**: `memoryTokenStore()` (default, safest),
  `localStorageTokenStore()` (SSR-safe memory fallback; tokens are
  XSS-readable), `cookieTokenStore()` (JS-written cookies are never
  `httpOnly` — for real httpOnly cookies the server must set them; see
  `@spanstack/next`), or any object implementing
  `getAccessToken/getRefreshToken/setTokens/clear`.
- **Form + query cores**: `createForm({initialValues, onSubmit, validate})`
  (values/errors/submitting, 422 auto-mapping via `mapValidationErrors`),
  `createQueryCache()` (dedupe, `staleTime`, `invalidateQueries`),
  `createMutation()` — the framework-free cores behind the React/Vue
  bindings.

### @spanstack/auth

```js
import { createAuth } from '@spanstack/auth';

const auth = createAuth(client);       // wires client refresh + failure
await auth.init();                     // restore session (refresh/me)
await auth.login({ email, password });
auth.subscribe((state) => render(state));  // {user, isAuthenticated, loading, initialized}
auth.hasRole('admin');
auth.hasPermission('notes:write');
await auth.logout();                   // always clears local state/tokens
```

Also `register`, `me`, `refresh`, `forgotPassword`, `resetPassword`,
`verifyEmail`. Endpoint paths are overridable. Tokens persist through the
client's token store.

#### Auth flow

```
register/login ──► {user, access_token, refresh_token, token_type, expires_in}
                   └─ tokens stored (client tokenStore), user in auth state
API call ──► Authorization: Bearer <access_token>
   └─ 401 ──► single-flight POST /api/auth/refresh {refresh_token}
                ├─ 200 {access_token, refresh_token(rotated)} ──► retry once
                └─ failure ──► tokens cleared, onAuthFailure, AuthError thrown
init() ──► access token? GET /api/auth/me : refresh token? refresh, then /me
logout ──► POST /api/auth/logout, local tokens/state always cleared
```

Backend contract (implemented by `spanstack-auth`, `mount_auth`):

| Endpoint | Body | Success `data` |
| --- | --- | --- |
| `POST /api/auth/register` | `{name,email,password}` | 201 `{user, access_token, refresh_token, token_type, expires_in}` |
| `POST /api/auth/login` | `{email,password}` | 200 same; 401 bad credentials |
| `POST /api/auth/refresh` | `{refresh_token}` | 200 rotated `{access_token, refresh_token, token_type, expires_in}` |
| `POST /api/auth/logout` | — | 200 `{logged_out:true}` |
| `GET /api/auth/me` | Bearer | 200 `{user}` |
| `POST /api/auth/forgot-password` | `{email}` | 200 |
| `POST /api/auth/reset-password` | `{token,password}` | 200 |
| `POST /api/auth/verify-email` | `{token}` | 200 |

`user` is `{id, name, email, roles:[], email_verified}`. Errors use
`{success:false, error:{status,message}}`, with `errors:{field:[messages]}`
added on 422.

### @spanstack/react

```jsx
import { AuthProvider, useAuth, useQuery, useMutation } from '@spanstack/react';

<AuthProvider auth={auth} client={client}><App /></AuthProvider>

const { user, login, logout } = useAuth();
const { data, isLoading } = useQuery(['notes'], () => client.get('/api/notes'), { staleTime: 30000 });
const create = useMutation({
  mutationFn: (title) => client.post('/api/notes', { title }),
  invalidate: ['notes'],
});
```

Plain JS (no JSX in the package, no build step). `createQueryCache` is
re-exported. Honesty note: hook rendering is not tested in this repo
(React is a peer and is not installed here); the cores are.

### @spanstack/vue

```js
import { SpanstackVue, useAuth, useQuery, useMutation } from '@spanstack/vue';

createApp(App).use(SpanstackVue, { auth, client }).mount('#app');

// in a component:
const { user, isAuthenticated, login, logout } = useAuth();
const { data, isLoading, refetch } = useQuery(['notes'], () => client.get('/api/notes'));
```

Vue 3 peer. Composable logic lives in `src/core.js` on injected Vue
primitives and is node-tested with a minimal stub.

### @spanstack/next

No `next` import — cookie/header accessors are passed in, so the guard and
cookie logic stay framework-agnostic and testable. Env vars:
`NEXT_PUBLIC_SPANSTACK_API_URL` (browser), `SPANSTACK_API_URL` (server).

```ts
import { createBrowserClient, createServerClient, createMiddleware } from '@spanstack/next';

const client = createBrowserClient();                       // client components
import { cookies, headers } from 'next/headers';
const server = createServerClient({ cookies: await cookies(), headers: await headers() });
const me = await server.get('/api/auth/me');                // per-request client!

// middleware.ts
import { NextResponse } from 'next/server';
const guard = createMiddleware({ protectedPrefixes: ['/dashboard'], loginPath: '/login' });
export function middleware(req) {
  const decision = guard(req);
  if (!decision.allow) return NextResponse.redirect(new URL(decision.redirect, req.url));
  return NextResponse.next();
}
```

Also `serializeCookie`/`parseCookies`, `authCookieHeaders` /
`clearAuthCookieHeaders` (httpOnly `Set-Cookie` strings for route handlers
proxying login/refresh), `getAuthTokens`, `createAuthGuard`. The guard
checks cookie *presence*, not validity — the API remains the authority.

### @spanstack/nuxt

Honest thin layer over `@spanstack/vue`: a plugin template generator, a
runtime-config helper, and composable wrappers delegating to `@spanstack/vue`.
Env vars: `NUXT_PUBLIC_SPANSTACK_API_URL`, `NUXT_SPANSTACK_API_URL`.

```js
import { generateNuxtPlugin, resolveNuxtRuntimeConfig } from '@spanstack/nuxt';
// write generateNuxtPlugin() to plugins/spanstack.ts in your Nuxt app;
// nuxt.config.ts: runtimeConfig: resolveNuxtRuntimeConfig(process.env)
```

In components use `useAuth`/`useQuery` from `@spanstack/vue` (the generated
plugin installs it), or wrap via `createNuxtComposables(...)`.

## WebSocket and SSE clients

```js
const ws = client.websocket('/ws', {
  onMessage: (data) => console.log(data),   // JSON-parsed when possible
  onOpen, onClose, reconnect: true,         // backoff + queued sends
});
ws.sendJson({ hello: 'world' });
ws.close();                                  // manual close: no reconnect

const events = client.events('/api/events', {
  events: { tick: (data) => console.log(data.tick) },
});
events.close();
```

Backend side: `@app.websocket("/ws")` handlers and `SSEResponse` for
`/api/events` (see the vanilla example). Note `EventSource` cannot send
`Authorization` headers — use cookie auth or a short-lived query token for
protected streams.

## Generators

```bash
spanstack create frontend my-app --framework react|next|vue|nuxt|vanilla \
    [--styling tailwind|bootstrap|none] [--typescript|--javascript]
spanstack create fullstack my-app --frontend react --styling tailwind
spanstack frontend detect [directory]     # framework/styling/package manager
spanstack frontend adopt [directory]      # write [frontend] into spanstack.toml
spanstack frontend matrix                 # compatibility matrix
```

Generated frontends reference the SDKs via `file:` (`--sdk-path` adjusts
the relative path). Fullstack generation also writes the `[frontend]`
section of `spanstack.toml`:

```toml
[frontend]
framework = "react"
directory = "frontend"
styling = "tailwind"
package_manager = "npm"
```

## Unified dev server

```bash
spanstack dev --app app.main:app            # backend + configured frontend
spanstack dev --backend-only                # API only
spanstack dev --frontend-only               # frontend only
spanstack dev --frontend-dir frontend       # override spanstack.toml
```

With a `[frontend]` config, `spanstack dev` runs the backend and the
frontend dev server together (installing frontend deps when needed),
injects the API URL env var for the framework, and proxies/serves as
configured. Without one it behaves as the plain backend dev server.
For production, serve a built frontend from the backend with
`spanstack_frontend.mount_frontend(app, "frontend/dist")` (SPA fallback,
hashed-asset cache headers, API prefixes excluded) — mount it last.

## Styling manager

```bash
spanstack styling list
spanstack styling add tailwind --dir frontend [--dry-run]
spanstack styling add bootstrap --dir frontend
spanstack styling check --dir frontend
spanstack styling remove tailwind --dir frontend
```

Supported: Tailwind CSS v3 (config + PostCSS) and Bootstrap 5 (CSS import
in the entry file), plus `none`. Planned (registry only): Sass/SCSS,
styled-components, Emotion, MUI, Chakra UI, Ant Design, Bulma, UnoCSS.
The Python API is `spanstack_frontend.add_styling` / `remove_styling` /
`check_styling` / `list_styling`.

## OpenAPI and typed client generation

```bash
spanstack openapi --app app.main:app [-o openapi.json]
spanstack generate:client --app app.main:app [-o src/spanstack-client.ts] [--class-name SpanstackClient]
```

Or in code: `app.openapi()` returns the OpenAPI 3.1 document and
`app.mount_openapi()` serves it (default `/openapi.json`). Route metadata
(validation schemas, summaries, tags, security) feeds the document; auth
routes are included. `generate:client` emits a typed TypeScript client
from the same document — a complement to, not a replacement for,
`@spanstack/client` (which adds refresh/retry/token-store behavior).

## Examples

| Example | What it shows |
| --- | --- |
| `examples/fullstack-vanilla` | Zero-install: backend serves frontend + `/sdk`; auth, notes CRUD, WebSocket echo, SSE |
| `examples/fullstack-react` | Vite React 18 + `@spanstack/react`, `/api` proxy to `spanstack dev` |
| `examples/fullstack-vue` | Vite Vue 3.5 + `@spanstack/vue`, composition API, `/api` proxy |

React/Vue examples are templates (the generator templates are built by
the Frontend CI workflow; the examples themselves are not separately
npm-built). Run them locally with `npm install && npm run dev` next to
`spanstack dev`.

## Globalization (0.19.0-alpha)

Generated apps default to English (`<html lang="en" dir="ltr">`).
The vanilla template ships a language switcher sample (en/es/ar/fa)
that switches `lang`/`dir` (RTL for ar/fa); the `@spanstack/i18n`
JS SDK (`createI18n`, `applyLocale`, switcher helpers) and the Nuxt
generator plugin provide the same for framework apps, with
`en es ar fa ps` sample locales. Studio has a shell language
switcher with RTL handling. See [global.md](global.md).

## Ready-made templates (0.20.0-alpha, optional)

`spanstack templates` / `spanstack new <name> --template <id>`
generate complete apps (saas/store/booking/lms/helpdesk/social)
whose frontend is vanilla JS on the `@spanstack/client`/`auth`/`i18n`
SDKs served by a Spanstack backend — no build step. Opt-in only;
see [templates.md](templates.md).
