// @spanstack/nuxt — thin Nuxt layer over @spanstack/vue. See ./core.js and README.
export {
  SPANSTACK_AUTH_KEY,
  SPANSTACK_CLIENT_KEY,
  createNuxtComposables,
  createNuxtPlugin,
  generateNuxtPlugin,
  resolveNuxtRuntimeConfig,
  useNuxtSpanstack,
} from './core.js';
import { generateNuxtPlugin } from './core.js';
export default generateNuxtPlugin;
