// Render tests for @spanstack/react hooks and @spanstack/vue
// composables against real React/Vue + jsdom.
//
// react, react-dom, vue and jsdom are NOT committed dependencies of
// this workspace (the SDKs stay zero-dependency), so these tests skip
// gracefully when they are absent. To run them for real:
//
//   npm install            # workspace links for @spanstack/*
//   npm install --no-save react@19.3.1 react-dom@19.3.1 vue@3.5.48 jsdom@31.3.0
//   node --test tests/render.test.js
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { mockFetch, ok } from './helpers.js';

let deps = null;
let loadError = null;
try {
  const [{ JSDOM }, React] = await Promise.all([import('jsdom'), import('react')]);
  const dom = new JSDOM('<!doctype html><html><body><div id="root"></div></body></html>', {
    url: 'http://localhost/',
  });
  // navigator is a getter-only global in modern Node: define, don't assign.
  for (const [key, value] of [
    ['window', dom.window],
    ['document', dom.window.document],
    ['navigator', dom.window.navigator],
  ]) {
    Object.defineProperty(globalThis, key, { value, configurable: true, writable: true });
  }
  for (const key of [
    'HTMLElement', 'Element', 'Node', 'SVGElement', 'MutationObserver',
    'Event', 'CustomEvent', 'getComputedStyle', 'requestAnimationFrame',
    'cancelAnimationFrame',
  ]) {
    globalThis[key] = dom.window[key];
  }
  globalThis.IS_REACT_ACT_ENVIRONMENT = true;
  const [ReactDOMClient, Vue, clientSdk, authSdk, reactSdk, vueSdk] = await Promise.all([
    import('react-dom/client'),
    import('vue'),
    import('../client/src/index.js'),
    import('../auth/src/index.js'),
    import('../react/src/index.js'),
    import('../vue/src/index.js'),
  ]);
  deps = { React: React.default ?? React, ReactDOMClient, Vue, clientSdk, authSdk, reactSdk, vueSdk };
} catch (err) {
  deps = null; // react/vue/jsdom not installed: skip below.
  loadError = err;
}

const skip = deps
  ? false
  : `react/react-dom/vue/jsdom not installed (see header): ${loadError?.message ?? 'unknown'}`;

function makeAuth() {
  const fetch = mockFetch((url) => {
    if (url.endsWith('/api/auth/login')) {
      return ok({
        user: { id: 1, name: 'Ada', email: 'ada@example.com', roles: ['admin'], email_verified: true },
        access_token: 'access-1',
        refresh_token: 'refresh-1',
        token_type: 'bearer',
        expires_in: 3600,
      });
    }
    if (url.endsWith('/api/posts')) return ok({ posts: [{ id: 1, title: 'Hello' }] });
    return ok({});
  });
  const client = deps.clientSdk.createClient({
    baseUrl: 'http://api.test',
    fetch,
    tokenStore: deps.clientSdk.memoryTokenStore(),
    retry: false,
  });
  return { client, auth: deps.authSdk.createAuth(client) };
}

test('react: AuthProvider/useAuth/useQuery render and update', { skip }, async () => {
  const { React, ReactDOMClient, reactSdk } = deps;
  const { client, auth } = makeAuth();
  const container = document.getElementById('root');
  let captured = null;
  function Probe() {
    const state = reactSdk.useAuth();
    captured = state;
    const query = reactSdk.useQuery(['posts'], () => client.get('/api/posts'), {
      enabled: state.isAuthenticated,
    });
    return React.createElement(
      'p',
      null,
      state.isAuthenticated
        ? `signed-in:${state.user.email}:${query.data?.posts?.[0]?.title ?? 'loading'}`
        : 'signed-out',
    );
  }
  const root = ReactDOMClient.createRoot(container);
  await React.act(async () => {
    root.render(
      React.createElement(reactSdk.AuthProvider, { auth, client }, React.createElement(Probe)),
    );
  });
  assert.equal(container.textContent, 'signed-out');
  await React.act(async () => {
    await captured.login({ email: 'ada@example.com', password: 'secret' });
  });
  // Flush the useQuery fetch triggered by becoming authenticated.
  await React.act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  assert.equal(container.textContent, 'signed-in:ada@example.com:Hello');
  await React.act(async () => {
    await captured.logout();
  });
  assert.equal(container.textContent, 'signed-out');
  await React.act(async () => root.unmount());
});

test('vue: SpanstackVue plugin + useAuth/useQuery render and update', { skip }, async () => {
  const { Vue, vueSdk } = deps;
  const { client, auth } = makeAuth();
  const container = document.createElement('div');
  document.body.appendChild(container);
  let captured = null;
  const Probe = Vue.defineComponent({
    setup() {
      const state = vueSdk.useAuth();
      captured = state;
      const query = vueSdk.useQuery(['vue-posts'], () => client.get('/api/posts'));
      return () =>
        Vue.h(
          'p',
          state.isAuthenticated.value
            ? `signed-in:${state.user.value.email}:${query.data.value?.posts?.[0]?.title ?? 'loading'}`
            : 'signed-out',
        );
    },
  });
  const app = Vue.createApp(Probe);
  app.use(vueSdk.SpanstackVue, { auth, client });
  app.mount(container);
  await Vue.nextTick();
  assert.equal(container.textContent, 'signed-out');
  await captured.login({ email: 'ada@example.com', password: 'secret' });
  await Vue.nextTick();
  await new Promise((resolve) => setTimeout(resolve, 0));
  await Vue.nextTick();
  assert.equal(container.textContent, 'signed-in:ada@example.com:Hello');
  await captured.logout();
  await Vue.nextTick();
  assert.equal(container.textContent, 'signed-out');
  app.unmount();
});
