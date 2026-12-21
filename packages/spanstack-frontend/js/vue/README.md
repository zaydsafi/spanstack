# @spanstack/vue

> **Unpublished.** The `@spanstack` npm scope has **not** been verified or
> claimed, and these packages are not on npm. Use them via `file:`
> references to this repository (see `../README.md`) until publishing is
> sorted out. Version `0.17.0-alpha`.

```js
import { createApp } from 'vue';
import { createClient } from '@spanstack/client';
import { createAuth } from '@spanstack/auth';
import { SpanstackVue, useAuth, useQuery } from '@spanstack/vue';

const client = createClient({ baseUrl: import.meta.env.VITE_SPANSTACK_API_URL });
const auth = createAuth(client);
createApp(App).use(SpanstackVue, { auth, client }).mount('#app');

// in a component:
const { user, isAuthenticated, login, logout } = useAuth();
const { data, isLoading, refetch } = useQuery(['notes'], () => client.get('/api/notes'));
```

Vue 3 is a peer dependency. Composable logic lives in `src/core.js` on
injected Vue primitives and is node-tested with a minimal stub; SFC
rendering itself is not tested in this repo (Vue not installed,
zero-dependency rule).
