import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createClient, memoryTokenStore } from '../client/src/index.js';
import { createAuth } from '../auth/src/index.js';
import { err, mockFetch, ok } from './helpers.js';

const USER = { id: 1, name: 'Ada', email: 'ada@example.com', roles: ['admin'], permissions: ['notes:write'], email_verified: true };
const TOKENS = { user: USER, access_token: 'a1', refresh_token: 'r1', token_type: 'bearer', expires_in: 900 };

function setup(handler) {
  const fetch = mockFetch(handler);
  const store = memoryTokenStore();
  const client = createClient({ baseUrl: 'http://api.test', fetch, tokenStore: store, retry: false });
  return { fetch, store, client, auth: createAuth(client) };
}

test('login stores tokens, sets user state, notifies subscribers', async () => {
  const { fetch, store, auth } = setup((url) =>
    url.endsWith('/api/auth/login') ? ok(TOKENS) : err(404, 'nope'),
  );
  const seen = [];
  const unsubscribe = auth.subscribe((s) => seen.push(s.isAuthenticated));
  const data = await auth.login({ email: 'ada@example.com', password: 'secret' });
  assert.equal(data.access_token, 'a1');
  assert.equal(store.getAccessToken(), 'a1');
  assert.equal(store.getRefreshToken(), 'r1');
  assert.equal(auth.getState().user.email, 'ada@example.com');
  assert.equal(auth.isAuthenticated, true);
  assert.deepEqual(seen, [false, true]); // loading, then authenticated
  assert.equal(fetch.calls[0].init.headers.Authorization, undefined);
  unsubscribe();
});

test('login 401 leaves state unauthenticated and throws AuthError', async () => {
  const { auth } = setup(() => err(401, 'Invalid credentials'));
  await assert.rejects(auth.login({ email: 'x@y.z', password: 'bad' }), /Invalid credentials/);
  assert.equal(auth.isAuthenticated, false);
  assert.equal(auth.getState().loading, false);
});

test('register + me + role/permission helpers', async () => {
  const { auth } = setup((url) => {
    if (url.endsWith('/register')) return ok(TOKENS, 201);
    if (url.endsWith('/me')) return ok({ user: USER });
    return err(404, 'nope');
  });
  await auth.register({ name: 'Ada', email: 'ada@example.com', password: 'secret123' });
  const user = await auth.me();
  assert.equal(user.name, 'Ada');
  assert.equal(auth.hasRole('admin'), true);
  assert.equal(auth.hasRole(['editor', 'admin']), true);
  assert.equal(auth.hasRole('editor'), false);
  assert.equal(auth.hasPermission('notes:write'), true);
  assert.equal(auth.hasPermission('notes:delete'), false);
});

test('logout clears tokens and state even when server call fails', async () => {
  const { store, auth } = setup((url) =>
    url.endsWith('/login') ? ok(TOKENS) : err(500, 'boom'),
  );
  await auth.login({ email: 'ada@example.com', password: 'secret' });
  const result = await auth.logout();
  assert.deepEqual(result, { logged_out: true });
  assert.equal(store.getAccessToken(), null);
  assert.equal(auth.isAuthenticated, false);
});

test('init restores session via /me; refresh-only restores via refresh first', async () => {
  const { store, auth, fetch } = setup((url) => {
    if (url.endsWith('/refresh')) return ok({ access_token: 'a2', refresh_token: 'r2', token_type: 'bearer', expires_in: 900 });
    if (url.endsWith('/me')) return ok({ user: USER });
    return err(404, 'nope');
  });
  assert.equal(await auth.init(), null); // no tokens at all
  assert.equal(auth.getState().initialized, true);

  store.setTokens({ accessToken: null, refreshToken: 'r1' });
  const user = await auth.init();
  assert.equal(user.email, 'ada@example.com');
  assert.equal(store.getAccessToken(), 'a2');
  assert.equal(store.getRefreshToken(), 'r2');
  assert.ok(fetch.calls.some((c) => c.url.endsWith('/api/auth/refresh')));
});

test('init with dead refresh token clears session and resolves null', async () => {
  const { store, auth } = setup(() => err(401, 'expired'));
  store.setTokens({ accessToken: 'old', refreshToken: 'dead' });
  assert.equal(await auth.init(), null);
  assert.equal(store.getAccessToken(), null);
  assert.equal(auth.isAuthenticated, false);
});

test('client 401 refresh wiring rotates tokens through auth endpoints', async () => {
  const { store, client, auth } = setup((url, init) => {
    if (url.endsWith('/login')) return ok(TOKENS);
    if (url.endsWith('/refresh')) return ok({ access_token: 'a2', refresh_token: 'r2', token_type: 'bearer', expires_in: 900 });
    if (url.endsWith('/api/profile')) {
      return init.headers.Authorization === 'Bearer a2' ? ok({ id: 1 }) : err(401, 'expired');
    }
    return err(404, 'nope');
  });
  await auth.login({ email: 'ada@example.com', password: 'secret' });
  assert.deepEqual(await client.get('/api/profile'), { id: 1 });
  assert.equal(store.getAccessToken(), 'a2');
  assert.equal(auth.isAuthenticated, true);
});

test('forgot/reset/verify post to contract endpoints without auth', async () => {
  const { fetch, auth } = setup(() => ok({ sent: true }));
  await auth.forgotPassword('ada@example.com');
  await auth.resetPassword('tok', 'new-password');
  await auth.verifyEmail('tok2');
  const bodies = fetch.calls.map((c) => [c.url.split('/api/')[1], JSON.parse(c.init.body)]);
  assert.deepEqual(bodies, [
    ['auth/forgot-password', { email: 'ada@example.com' }],
    ['auth/reset-password', { token: 'tok', password: 'new-password' }],
    ['auth/verify-email', { token: 'tok2' }],
  ]);
});
