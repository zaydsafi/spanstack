// Framework-free core of @spanstack/react.
import type { SpanstackAuth, AuthState } from '@spanstack/auth';
import type { QueryEntry, QueryKey } from '@spanstack/client';
export function bindAuthState(auth: SpanstackAuth, setState: (state: AuthState) => void): () => void;
export function normalizeQueryArgs(
  keyOrOptions: QueryKey | { queryKey: QueryKey; queryFn: () => Promise<unknown>; [k: string]: unknown },
  fetcher?: () => Promise<unknown>,
  options?: Record<string, unknown>,
): { key: QueryKey; fetcher: () => Promise<unknown>; options: Record<string, unknown> };
export interface QueryResult<T = unknown> {
  data: T | undefined; error: unknown; status: string;
  isLoading: boolean; isError: boolean; isSuccess: boolean; isStale: boolean;
  refetch: () => Promise<T>;
}
export function queryResult<T>(entry: QueryEntry<T> | undefined, refetch: () => Promise<T>): QueryResult<T>;
