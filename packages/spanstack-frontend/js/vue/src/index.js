// @spanstack/vue — Vue 3 plugin + composables for Spanstack.
//
//   const client = createClient({ baseUrl });
//   const auth = createAuth(client);
//   app.use(SpanstackVue, { auth, client });
//   // in a component:
//   const { user, login, logout } = useAuth();
//   const { data, isLoading } = useQuery(['notes'], () => client.get('/api/notes'));
//
// Vue is a peer dependency. Logic lives in ./core.js on injected
// primitives so it can be unit-tested without Vue installed.

import { computed, inject, onUnmounted, reactive, ref } from 'vue';
import { createMutation, createQueryCache } from '@spanstack/client';
import {
  SPANSTACK_AUTH_KEY,
  SPANSTACK_CLIENT_KEY,
  SPANSTACK_QUERY_CACHE_KEY,
  createVueAuth,
  createVueMutation,
  createVueQuery,
} from './core.js';

export {
  SPANSTACK_AUTH_KEY,
  SPANSTACK_CLIENT_KEY,
  SPANSTACK_QUERY_CACHE_KEY,
  createVueAuth,
  createVueMutation,
  createVueQuery,
} from './core.js';
export { createMutation, createQueryCache } from '@spanstack/client';

const primitives = { ref, reactive, computed };
export const defaultQueryCache = createQueryCache();

export const SpanstackVue = {
  install(app, options = {}) {
    const { auth, client } = options;
    const queryCache = options.queryCache ?? defaultQueryCache;
    if (!auth && !client) {
      throw new Error('app.use(SpanstackVue, { auth, client }) needs an auth store and/or client.');
    }
    app.provide(SPANSTACK_AUTH_KEY, auth ?? null);
    app.provide(SPANSTACK_CLIENT_KEY, client ?? auth?.client ?? null);
    app.provide(SPANSTACK_QUERY_CACHE_KEY, queryCache);
    app.config.globalProperties.$spanstack = { auth, client: client ?? auth?.client, queryCache };
    if (auth && options.init !== false && !auth.getState().initialized) {
      auth.init();
    }
  },
};

export function useSpanstackClient() {
  const client = inject(SPANSTACK_CLIENT_KEY, null);
  if (!client) throw new Error('useSpanstackClient: install SpanstackVue plugin first.');
  return client;
}

export function useAuth() {
  const auth = inject(SPANSTACK_AUTH_KEY, null);
  if (!auth) throw new Error('useAuth: install SpanstackVue plugin with { auth } first.');
  const bound = createVueAuth(auth, primitives);
  onUnmounted(bound.dispose);
  return bound;
}

export function useQuery(key, fetcher, options = {}) {
  const cache = inject(SPANSTACK_QUERY_CACHE_KEY, defaultQueryCache);
  const query = createVueQuery(cache, key, fetcher, primitives, options);
  onUnmounted(query.dispose);
  return query;
}

export function useMutation(options) {
  const cache = inject(SPANSTACK_QUERY_CACHE_KEY, defaultQueryCache);
  const mutation = createVueMutation(createMutation, cache, primitives, options);
  onUnmounted(mutation.dispose);
  return mutation;
}

export function invalidateQueries(keyOrPrefix, cache = defaultQueryCache) {
  return cache.invalidateQueries(keyOrPrefix);
}

export default SpanstackVue;
