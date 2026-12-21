// Framework-agnostic core of @spanstack/next.
export const ACCESS_COOKIE: string;
export const REFRESH_COOKIE: string;
export function resolveApiUrl(env?: Record<string, string | undefined>,
  options?: { server?: boolean }): string;
export interface CookieOptions {
  path?: string; maxAge?: number; expires?: Date | string; domain?: string;
  sameSite?: string; httpOnly?: boolean; secure?: boolean;
}
export function serializeCookie(name: string, value: string, options?: CookieOptions): string;
export function authCookieHeaders(
  tokens: { accessToken?: string; refreshToken?: string; access_token?: string; refresh_token?: string },
  options?: CookieOptions & { accessName?: string; refreshName?: string;
    accessMaxAge?: number; refreshMaxAge?: number }): string[];
export function clearAuthCookieHeaders(options?: { accessName?: string; refreshName?: string; path?: string }): string[];
export type CookieSource = string | Record<string, string> |
  { get(name: string): { value: string } | string | undefined } | null | undefined;
export function parseCookies(source: CookieSource): Record<string, string>;
export function getAuthTokens(source: CookieSource,
  options?: { accessName?: string; refreshName?: string }):
  { accessToken: string | null; refreshToken: string | null };
export interface GuardDecision {
  allow: boolean; pathname: string; redirect?: string; status?: number;
}
export function createAuthGuard(options?: {
  loginPath?: string; protectedPrefixes?: string[]; publicPaths?: string[];
  accessName?: string; refreshName?: string;
}): (reqLike: unknown) => GuardDecision;
