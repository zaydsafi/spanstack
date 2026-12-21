import { createApp } from 'vue';
import { createClient, localStorageTokenStore } from '@spanstack/client';
import { createAuth } from '@spanstack/auth';
import { SpanstackVue } from '@spanstack/vue';
import App from './App.vue';
import './styles.css';

const client = createClient({
  baseUrl: import.meta.env.VITE_SPANSTACK_API_URL ?? '',
  tokenStore: localStorageTokenStore(),
});
const auth = createAuth(client);

createApp(App).use(SpanstackVue, { auth, client }).mount('#app');
