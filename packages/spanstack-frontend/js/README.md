# Spanstack frontend JS SDKs

Zero-dependency, plain-ESM JavaScript SDKs for Spanstack backends
(Milestones 5–6, 9). No build step: every package is hand-written ESM plus
hand-written `.d.ts` typings.

> **Unpublished.** The `@spanstack` npm scope has **not** been verified or
> claimed, and these packages are not on npm. Use them via `file:`
> references to this repository (see `../README.md`) until publishing is
> sorted out. Version `0.14.0-alpha`.

## Layout

Each package uses the same layout:

```
<package>/
  package.json     name @spanstack/<package>, version 0.14.0-alpha, type module,
                   exports map, sideEffects: false, peer deps where relevant
  src/index.js     entry point (src/core.js = framework-free, node-testable
                   core where a framework peer is involved)
  index.d.ts       TypeScript declarations (core.d.ts for ./core)
  README.md
```

| Package | Purpose |
| --- | --- |
| `@spanstack/client` | HTTP client: envelope unwrap, Bearer injection, refresh-on-401 (single-flight), idempotent retries, timeouts, typed errors, uploads, WebSocket/SSE wrappers, token stores, form + query-cache cores |
| `@spanstack/auth` | login/register/logout/me/refresh/password flows + observable auth state, roles/permissions |
| `@spanstack/react` | `AuthProvider`, `useAuth`, `useQuery`, `useMutation` (React peer) |
| `@spanstack/vue` | Vue 3 plugin + `useAuth`/`useQuery`/`useMutation` composables (Vue peer) |
| `@spanstack/next` | Server/browser clients, auth-cookie helpers, middleware guard — no `next` import |
| `@spanstack/nuxt` | Nuxt plugin template/generator, runtime-config helper, composable wrappers (thin layer over `@spanstack/vue`) |
| `@spanstack/ai` | AI client (Milestone 6): chat, SSE streaming, RAG ask with citations, agent runs, usage; typed errors |
| `@spanstack/data` | Data client (Milestone 9): workbook import, cell edits, analytics, charts, reports against Studio `/api/data/*`; typed errors |

Inter-package dependencies are **peer dependencies**, so install/list every
package you use.

## Using from this repository (`file:`)

```jsonc
// your app's package.json
{
  "dependencies": {
    "@spanstack/client": "file:../../packages/spanstack-frontend/js/client",
    "@spanstack/auth": "file:../../packages/spanstack-frontend/js/auth",
    "@spanstack/react": "file:../../packages/spanstack-frontend/js/react",
    "@spanstack/ai": "file:../../packages/spanstack-frontend/js/ai",
    "@spanstack/data": "file:../../packages/spanstack-frontend/js/data"
  }
}
```

Adjust the relative path to your app. The `examples/fullstack-react` and
`examples/fullstack-vue` apps show working `file:` wiring; the vanilla
example imports the SDK over HTTP from a `/sdk` static mount instead
(zero install).

## Tests

```bash
node --test packages/spanstack-frontend/js/tests/*.test.js
# or, from this directory: npm test
```

Tests use only `node:test` + `node:assert` with mock fetch/WebSocket —
no installs. React/Vue hook *rendering* is not covered (no framework
installed); the framework-free cores behind the hooks are.
