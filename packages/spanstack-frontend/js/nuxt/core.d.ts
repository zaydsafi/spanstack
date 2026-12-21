// Core of @spanstack/nuxt (thin layer over @spanstack/vue).
import type { SpanstackAuth } from '@spanstack/auth';
import type { SpanstackClient } from '@spanstack/client';
export const SPANSTACK_AUTH_KEY: string;
export const SPANSTACK_CLIENT_KEY: string;
export function resolveNuxtRuntimeConfig(env?: Record<string, string | undefined>): {
  spanstackApiUrl: string; public: { spanstackApiUrl: string };
};
export function generateNuxtPlugin(options?: {
  apiUrlExpression?: string;
  /** Default locale for the generated app (default: 'en'). */
  locale?: string;
  /** Supported locales offered by the generated switcher. */
  locales?: string[];
}): string;
export function createNuxtPlugin(instances: { auth?: SpanstackAuth; client?: SpanstackClient }):
  (nuxtApp: unknown) => { provide: { spanstackAuth: SpanstackAuth | null; spanstackClient: SpanstackClient | null } };
export function useNuxtSpanstack(nuxtApp: unknown):
  { auth: SpanstackAuth | null; client: SpanstackClient | null };
export function createNuxtComposables(vueComposables: {
  useAuth?: (...args: unknown[]) => unknown;
  useQuery?: (...args: unknown[]) => unknown;
  useMutation?: (...args: unknown[]) => unknown;
}): {
  useAuth(...args: unknown[]): unknown;
  useQuery(...args: unknown[]): unknown;
  useMutation(...args: unknown[]): unknown;
};
