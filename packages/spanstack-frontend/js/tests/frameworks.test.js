import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createClient, createMutation, createQueryCache, memoryTokenStore } from '../client/src/index.js';
import { createAuth } from '../auth/src/index.js';
import { bindAuthState, normalizeQueryArgs, queryResult } from '../react/src/core.js';
import { createVueAuth, createVueMutation, createVueQuery } from '../vue/src/core.js';
import {
  authCookieHeaders,
  clearAuthCookieHeaders,
  createAuthGuard,
  getAuthTokens,
  parseCookies,
  resolveApiUrl,
  serializeCookie,
} from '../next/src/core.js';
import {
  createNuxtComposables,
  createNuxtPlugin,
  generateNuxtPlugin,
  resolveNuxtRuntimeConfig,
  useNuxtSpanstack,
} from '../nuxt/src/core.js';
import { ok, mockFetch } from './helpers.js';

// Minimal Vue primitives stub: ref/reactive/computed with .value semantics.
function vueStub() {
  return {
    ref: (value) => ({ value }),
    reactive: (obj) => obj,
    computed: (getter) => ({
      get value() { return getter(); },
    }),
  };
}

async function loggedInAuth() {
  const fetch = mockFetch(() =>
    ok({
      user: { id: 1, name: 'Ada', email: 'ada@example.com', roles: ['admin'], email_verified: true },
      access_token: 'a1', refresh_token: 'r1', token_type: 'bearer', expires_in: 900,
    }),
  );
  const client = createClient({ fetch, tokenStore: memoryTokenStore(), retry: false });
  const auth = createAuth(client);
  return { client, auth };
}

test('react core: bindAuthState, normalizeQueryArgs, queryResult', async () => {
  const { auth } = await loggedInAuth();
  const states = [];
  const unbind = bindAuthState(auth, (s) => states.push(s.isAuthenticated));
  await auth.login({ email: 'ada@example.com', password: 'x' });
  assert.deepEqual(states, [false, false, true]);
  unbind();

  assert.deepEqual(normalizeQueryArgs(['notes'], () => {}, { staleTime: 5 }).key, ['notes']);
  const objectForm = normalizeQueryArgs({ queryKey: 'profile', queryFn: () => {}, staleTime: 9 });
  assert.equal(objectForm.key, 'profile');
  assert.equal(objectForm.options.staleTime, 9);

  const result = queryResult(
    { data: [1], error: null, status: 'success', isStale: false },
    async () => [2],
  );
  assert.equal(result.isSuccess, true);
  assert.equal(result.isLoading, false);
  assert.deepEqual(await result.refetch(), [2]);
});

test('vue core composables work on stub primitives', async () => {
  const { client, auth } = await loggedInAuth();
  const primitives = vueStub();
  const bound = createVueAuth(auth, primitives);
  assert.equal(bound.isAuthenticated.value, false);
  await bound.login({ email: 'ada@example.com', password: 'x' });
  assert.equal(bound.isAuthenticated.value, true);
  assert.equal(bound.user.value.name, 'Ada');
  assert.equal(bound.hasRole('admin'), true);
  bound.dispose();

  const cache = createQueryCache();
  const query = createVueQuery(cache, ['notes'], async () => [{ id: 1 }], primitives);
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(query.data.value, [{ id: 1 }]);
  assert.equal(query.isSuccess.value, true);
  query.dispose();

  const mutation = createVueMutation(createMutation, cache, primitives, {
    mutationFn: async (title) => ({ title }),
    invalidate: ['notes'],
  });
  await mutation.mutate('Hi');
  assert.deepEqual(mutation.data.value, { title: 'Hi' });
  assert.equal(cache.getEntry(['notes']).isStale, true);
  mutation.dispose();
  assert.ok(client);
});

test('next core: cookies serialize/parse, auth headers, env resolution', () => {
  const cookie = serializeCookie('spanstack_access_token', 'a b', { maxAge: 60, secure: true });
  assert.match(cookie, /^spanstack_access_token=a%20b; Path=\/; Max-Age=60; SameSite=Lax; HttpOnly; Secure$/);
  assert.deepEqual(parseCookies('a=1; spanstack_access_token=x%20y; b=2'), {
    a: '1', spanstack_access_token: 'x y', b: '2',
  });
  assert.deepEqual(getAuthTokens('spanstack_access_token=at; spanstack_refresh_token=rt'), {
    accessToken: 'at', refreshToken: 'rt',
  });
  const storeLike = { get: (name) => (name === 'spanstack_access_token' ? { value: 'at2' } : undefined) };
  assert.equal(getAuthTokens(storeLike).accessToken, 'at2');

  const headers = authCookieHeaders({ access_token: 'at', refresh_token: 'rt' }, { secure: true });
  assert.equal(headers.length, 2);
  assert.match(headers[0], /HttpOnly/);
  assert.match(clearAuthCookieHeaders()[0], /Max-Age=0/);

  const env = { NEXT_PUBLIC_SPANSTACK_API_URL: 'http://public', SPANSTACK_API_URL: 'http://internal' };
  assert.equal(resolveApiUrl(env), 'http://public');
  assert.equal(resolveApiUrl(env, { server: true }), 'http://internal');
});

test('next core: middleware guard decisions', () => {
  const guard = createAuthGuard({ protectedPrefixes: ['/dashboard'], loginPath: '/login' });
  assert.deepEqual(guard({ nextUrl: { pathname: '/' }, cookies: {} }), { allow: true, pathname: '/' });
  const denied = guard({ nextUrl: { pathname: '/dashboard/notes' }, headers: new Map() });
  assert.equal(denied.allow, false);
  assert.equal(denied.redirect, '/login?next=%2Fdashboard%2Fnotes');
  assert.equal(denied.status, 307);
  const allowed = guard({
    url: 'http://localhost:3000/dashboard',
    headers: { cookie: 'spanstack_access_token=at' },
  });
  assert.equal(allowed.allow, true);
  assert.equal(guard('/login').allow, true);
});

test('nuxt core: runtime config, plugin template, wrappers delegate', async () => {
  assert.deepEqual(
    resolveNuxtRuntimeConfig({ NUXT_PUBLIC_SPANSTACK_API_URL: 'http://api', NUXT_SPANSTACK_API_URL: 'http://internal' }),
    { spanstackApiUrl: 'http://internal', public: { spanstackApiUrl: 'http://api' } },
  );
  const template = generateNuxtPlugin();
  assert.match(template, /defineNuxtPlugin/);
  assert.match(template, /@spanstack\/vue/);
  assert.match(template, /config\.public\.spanstackApiUrl/);

  const { auth, client } = await loggedInAuth();
  const plugin = createNuxtPlugin({ auth, client });
  const provided = {};
  const result = plugin({ provide: (k, v) => { provided[k] = v; } });
  assert.equal(result.provide.spanstackAuth, auth);
  assert.equal(provided['spanstack:client'], client);
  assert.equal(useNuxtSpanstack({ $spanstackAuth: auth }).client, client);

  const composables = createNuxtComposables({
    useAuth: () => 'auth-composable',
    useQuery: (key) => `query:${key}`,
  });
  assert.equal(composables.useAuth(), 'auth-composable');
  assert.equal(composables.useQuery('notes'), 'query:notes');
  assert.throws(() => composables.useMutation(), /@spanstack\/vue/);
});
