// Shared types for the Studio backend contract.
//
// Backend: `spanstack studio --port 8765 --workspace PATH` serves the Studio
// web UI + APIs on 127.0.0.1 with a per-launch token (URL `?token=`,
// header `X-Studio-Token`). The same contract is used in web mode and by
// this desktop shell, which spawns that backend as a sidecar process.

export interface FileNode {
  name: string;
  /** Workspace-relative path, forward slashes. */
  path: string;
  kind: "file" | "directory";
  children?: FileNode[];
}

export interface FileContent {
  path: string;
  content: string;
  /** Monaco language id if the backend knows it; else inferred by extension. */
  language?: string;
  /** Opaque revision/mtime token for conflict detection, when provided. */
  revision?: string;
}

export type DiagnosticSeverity = "error" | "warning" | "info" | "hint";

export interface Diagnostic {
  path: string;
  /** 1-based, LSP-style. */
  line: number;
  column: number;
  endLine?: number;
  endColumn?: number;
  severity: DiagnosticSeverity;
  message: string;
  source?: string;
  code?: string;
}

export interface CompletionItem {
  label: string;
  kind?: string;
  detail?: string;
  documentation?: string;
  insertText?: string;
}

export interface GitFileStatus {
  path: string;
  /** Two-letter porcelain code, e.g. " M", "A ", "??". */
  status: string;
  staged: boolean;
}

export interface GitStatus {
  branch: string | null;
  ahead?: number;
  behind?: number;
  files: GitFileStatus[];
}

export interface LogEntry {
  timestamp: string;
  level: "debug" | "info" | "warning" | "error";
  source: string;
  message: string;
}

export interface StudioTask {
  id: string;
  label: string;
  command?: string;
  running?: boolean;
}

export interface OpenTab {
  path: string;
  content: string;
  language: string;
  dirty: boolean;
  revision?: string;
}

export type SidebarView = "explorer" | "git" | "debug";
export type PanelTab = "terminal" | "logs" | "problems" | "debug";

/** Infer a Monaco language id from a file path. */
export function languageForPath(path: string): string {
  const name = path.split("/").pop() ?? path;
  const ext = name.includes(".") ? name.split(".").pop()!.toLowerCase() : "";
  const byExt: Record<string, string> = {
    spans: "spanstack",
    py: "python",
    rs: "rust",
    ts: "typescript",
    tsx: "typescript",
    js: "javascript",
    jsx: "javascript",
    mjs: "javascript",
    json: "json",
    toml: "toml",
    yaml: "yaml",
    yml: "yaml",
    md: "markdown",
    html: "html",
    css: "css",
    sh: "shell",
    sql: "sql",
  };
  if (name === "Dockerfile") return "dockerfile";
  return byExt[ext] ?? "plaintext";
}
