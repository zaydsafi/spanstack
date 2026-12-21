# @spanstack/nuxt

> **Unpublished.** The `@spanstack` npm scope has **not** been verified or
> claimed, and these packages are not on npm. Use them via `file:`
> references to this repository (see `../README.md`) until publishing is
> sorted out. Version `0.17.0-alpha`.

**Honest thin layer** over `@spanstack/vue`: a plugin template generator, a
runtime-config helper, and composable wrappers that delegate to
`@spanstack/vue`. No `nuxt`/`vue` import in this package.

```js
// Generate plugins/spanstack.ts in your Nuxt app:
import { generateNuxtPlugin, resolveNuxtRuntimeConfig } from '@spanstack/nuxt';
import { writeFileSync } from 'node:fs';
writeFileSync('plugins/spanstack.ts', generateNuxtPlugin());

// nuxt.config.ts
export default defineNuxtConfig({
  runtimeConfig: resolveNuxtRuntimeConfig(process.env),
});
```

Env vars: `NUXT_PUBLIC_SPANSTACK_API_URL` (browser), `NUXT_SPANSTACK_API_URL`
(server). In components, use `useAuth`/`useQuery` from `@spanstack/vue`
(the generated plugin installs it), or wrap them via
`createNuxtComposables({ useAuth, useQuery, useMutation })` to import
everything from one place. `useNuxtSpanstack(useNuxtApp())` reads the
provided auth/client.
