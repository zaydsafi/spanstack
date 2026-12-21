# @spanstack/react

> **Unpublished.** The `@spanstack` npm scope has **not** been verified or
> claimed, and these packages are not on npm. Use them via `file:`
> references to this repository (see `../README.md`) until publishing is
> sorted out. Version `0.16.0-alpha`.

```jsx
import { createClient } from '@spanstack/client';
import { createAuth } from '@spanstack/auth';
import { AuthProvider, useAuth, useQuery, useMutation } from '@spanstack/react';

const client = createClient({ baseUrl: import.meta.env.VITE_SPANSTACK_API_URL });
const auth = createAuth(client);

export function Root() {
  return <AuthProvider auth={auth} client={client}><App /></AuthProvider>;
}

function Notes() {
  const { user, logout } = useAuth();
  const { data, isLoading } = useQuery(['notes'], () => client.get('/api/notes'));
  const create = useMutation({
    mutationFn: (title) => client.post('/api/notes', { title }),
    invalidate: ['notes'],
  });
  ...
}
```

Plain JS, no JSX in the package (no build step needed). React 18 is a
peer dependency; `@spanstack/client`/`@spanstack/auth` are peers too.

**Tested vs not:** the query cache / mutation / form cores live in
`@spanstack/client` and are covered by node tests; `src/core.js` helpers are
covered too. Hook *rendering* is **not** tested in this repo (React is not
installed here, zero-dependency rule) — hooks are thin wrappers over the
tested cores. `createQueryCache` is re-exported from this package.
