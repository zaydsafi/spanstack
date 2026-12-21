// Type declarations for @spanstack/next.
import type { ClientOptions, SpanstackClient } from '@spanstack/client';
import type { CookieSource, GuardDecision } from './core';
export * from './core';
export function createBrowserClient(options?: ClientOptions & {
  env?: Record<string, string | undefined> }): SpanstackClient;
export function createServerClient(options?: {
  baseUrl?: string; env?: Record<string, string | undefined>;
  cookies?: CookieSource; cookieHeader?: string;
  headers?: Headers | Record<string, string>;
  forwardHeaders?: Record<string, string>;
  fetch?: typeof fetch; timeout?: number;
  retry?: ClientOptions['retry'];
  accessName?: string; refreshName?: string;
}): SpanstackClient;
export function createMiddleware(options?: {
  loginPath?: string; protectedPrefixes?: string[]; publicPaths?: string[];
}): (req: unknown) => GuardDecision;
export default createBrowserClient;
