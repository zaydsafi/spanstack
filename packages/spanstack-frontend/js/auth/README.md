# @spanstack/auth

> **Unpublished.** The `@spanstack` npm scope has **not** been verified or
> claimed, and these packages are not on npm. Use them via `file:`
> references to this repository (see `../README.md`) until publishing is
> sorted out. Version `0.16.0-alpha`.

```js
import { createClient, localStorageTokenStore } from '@spanstack/client';
import { createAuth } from '@spanstack/auth';

const client = createClient({ baseUrl: 'http://localhost:8000', tokenStore: localStorageTokenStore() });
const auth = createAuth(client);
await auth.init();                                  // restore session
await auth.login({ email, password });
auth.subscribe((state) => console.log(state.user));
auth.hasRole('admin'); auth.hasPermission('notes:write');
await auth.logout();                                // always clears locally
```

Methods: `register`, `login`, `logout`, `me`, `refresh`, `init`,
`forgotPassword`, `resetPassword`, `verifyEmail`, `hasRole`,
`hasPermission`, `getState`, `subscribe`. State:
`{ user, isAuthenticated, loading, initialized }`.

`createAuth` wires the client's refresh-on-401 handler and auth-failure
callback (opt out with `{ wireClient: false }`). Tokens persist through
the client's token store. Endpoint paths are overridable via
`{ endpoints: { login: '/api/auth/login', ... } }`.
