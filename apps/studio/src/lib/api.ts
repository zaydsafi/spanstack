// Typed client for the `spanstack studio` backend contract.
//
// Connection resolution, in order:
//   1. Explicit `setStudioConnection(baseUrl, token)` — used by the Tauri
//      shell after the `studio_start` command spawns the backend sidecar
//      and returns its loopback URL + per-launch token.
//   2. `VITE_STUDIO_URL` / `VITE_STUDIO_TOKEN` env vars (Vite dev mode).
//   3. `?token=` in the page URL (web mode: the backend serves this UI and
//      hands the token over in the launch URL). The token is moved to
//      sessionStorage and stripped from the address bar.
//   4. Same origin (web mode default), or http://127.0.0.1:8765 when the
//      page itself is served by Vite on :1420.
//
// Every request carries `X-Studio-Token` when a token is known. The token
// is never persisted to localStorage and never sent anywhere except the
// loopback backend origin resolved above.

import type {
  CompletionItem,
  Diagnostic,
  FileContent,
  FileNode,
  GitStatus,
  LogEntry,
  StudioTask,
} from "./types";

interface Connection {
  baseUrl: string;
  token: string | null;
}

const TOKEN_KEY = "spanstack-studio-token";

function initialConnection(): Connection {
  const envUrl = import.meta.env.VITE_STUDIO_URL as string | undefined;
  const envToken = import.meta.env.VITE_STUDIO_TOKEN as string | undefined;

  let token: string | null = envToken ?? null;
  try {
    const params = new URLSearchParams(window.location.search);
    const urlToken = params.get("token");
    if (urlToken) {
      token = urlToken;
      sessionStorage.setItem(TOKEN_KEY, urlToken);
      params.delete("token");
      const query = params.toString();
      window.history.replaceState(
        null,
        "",
        window.location.pathname + (query ? `?${query}` : "") + window.location.hash,
      );
    } else if (!token) {
      token = sessionStorage.getItem(TOKEN_KEY);
    }
  } catch {
    // sessionStorage/history may be unavailable in some webviews; the
    // in-memory token above still works for this launch.
  }

  let baseUrl = envUrl ?? "";
  if (!baseUrl) {
    // Vite dev server: the backend runs separately on its default port.
    // Desktop (Tauri) origin is tauri://localhost (Windows:
    // http://tauri.localhost): it serves only the bundled UI, so API
    // calls there return index.html. Leave baseUrl empty until the
    // shell injects the real backend origin via setStudioConnection.
    const desktopOrigin =
      window.location.protocol === "tauri:" ||
      window.location.hostname === "tauri.localhost";
    baseUrl = desktopOrigin
      ? ""
      : window.location.port === "1420"
        ? "http://127.0.0.1:8765"
        : window.location.origin;
  }
  return { baseUrl: baseUrl.replace(/\/$/, ""), token };
}

let connection: Connection = initialConnection();

export function setStudioConnection(baseUrl: string, token: string | null): void {
  connection = { baseUrl: baseUrl.replace(/\/$/, ""), token };
  try {
    if (token) sessionStorage.setItem(TOKEN_KEY, token);
  } catch {
    /* in-memory only */
  }
}

export function studioBaseUrl(): string {
  return connection.baseUrl;
}

export function studioToken(): string | null {
  return connection.token;
}

/** Absolute ws:// URL for a backend websocket path, with the token attached. */
export function studioWsUrl(path: string): string {
  const url = new URL(path, connection.baseUrl + "/");
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  if (connection.token) url.searchParams.set("token", connection.token);
  return url.toString();
}

export class StudioApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = "StudioApiError";
  }
}

export const BACKEND_NOT_STARTED_MESSAGE =
  "Studio backend is not running. Install the Spanstack CLI " +
  "(`pip install spanstack`, or from the framework folder: " +
  "`pip install -e .`), make sure `spanstack --version` works in a " +
  "terminal, then restart Spanstack Studio.";

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  if (!connection.baseUrl) {
    throw new StudioApiError(BACKEND_NOT_STARTED_MESSAGE, 0);
  }
  const headers = new Headers(init.headers);
  if (connection.token) headers.set("X-Studio-Token", connection.token);
  if (init.body !== undefined) headers.set("Content-Type", "application/json");
  let response: Response;
  try {
    response = await fetch(connection.baseUrl + path, { ...init, headers });
  } catch {
    throw new StudioApiError(
      `Cannot reach the Studio backend at ${connection.baseUrl}. ` +
        "Is `spanstack studio` running?",
      0,
    );
  }
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = (await response.json()) as { error?: string; detail?: string };
      detail = body.error ?? body.detail ?? detail;
    } catch {
      /* non-JSON error body */
    }
    throw new StudioApiError(detail, response.status);
  }
  if (response.status === 204) return undefined as T;
  const contentType = response.headers.get("content-type") ?? "";
  if (!contentType.includes("json")) {
    // e.g. the desktop shell origin returning index.html for /api/*
    throw new StudioApiError(
      `Studio backend at ${connection.baseUrl} returned ` +
        `${contentType || "a non-JSON response"} instead of JSON. ` +
        BACKEND_NOT_STARTED_MESSAGE,
      response.status,
    );
  }
  return (await response.json()) as T;
}

const post = <T>(path: string, body: unknown): Promise<T> =>
  request<T>(path, { method: "POST", body: JSON.stringify(body) });

// -- Files ---------------------------------------------------------------
export const filesApi = {
  /** Workspace file tree (root when `path` is omitted). */
  tree: (path = "") =>
    request<{ root: string; tree: FileNode[] }>(
      `/api/files/tree${path ? `?path=${encodeURIComponent(path)}` : ""}`,
    ),
  read: (path: string) =>
    request<FileContent>(`/api/files/read?path=${encodeURIComponent(path)}`),
  write: (path: string, content: string, revision?: string) =>
    post<{ path: string; revision?: string }>("/api/files/write", {
      path,
      content,
      revision,
    }),
  create: (path: string, kind: "file" | "directory") =>
    post<{ path: string }>("/api/files/create", { path, kind }),
  remove: (path: string) => post<{ path: string }>("/api/files/delete", { path }),
  rename: (from: string, to: string) =>
    post<{ path: string }>("/api/files/rename", { from, to }),
};

// -- Editor intelligence (backed by the same engine as `spanstack lsp`) ----
export const editorApi = {
  diagnostics: (path: string, content: string) =>
    post<{ diagnostics: Diagnostic[] }>("/api/editor/diagnostics", { path, content }),
  completions: (path: string, content: string, line: number, column: number) =>
    post<{ items: CompletionItem[] }>("/api/editor/completions", {
      path,
      content,
      line,
      column,
    }),
  hover: (path: string, content: string, line: number, column: number) =>
    post<{ contents: string | null }>("/api/editor/hover", {
      path,
      content,
      line,
      column,
    }),
};

// -- Git -------------------------------------------------------------------
export const gitApi = {
  status: () => request<GitStatus>("/api/git/status"),
  diff: (path: string, staged = false) =>
    request<{ path: string; diff: string }>(
      `/api/git/diff?path=${encodeURIComponent(path)}&staged=${staged}`,
    ),
  stage: (paths: string[]) => post<{ ok: true }>("/api/git/stage", { paths }),
  unstage: (paths: string[]) => post<{ ok: true }>("/api/git/unstage", { paths }),
  commit: (message: string) =>
    post<{ ok: true; commit?: string }>("/api/git/commit", { message }),
};

// -- Logs & tasks ------------------------------------------------------------
export const logsApi = {
  list: (limit = 200) =>
    request<{ logs: LogEntry[] }>(`/api/logs?limit=${limit}`),
};

export const tasksApi = {
  list: () => request<{ tasks: StudioTask[] }>("/api/tasks"),
  run: (id: string) => post<{ ok: true; task: StudioTask }>("/api/tasks/run", { id }),
  stop: (id: string) => post<{ ok: true }>("/api/tasks/stop", { id }),
};
