// Bridge to the Tauri shell (desktop mode only).
//
// In web mode and Vite dev mode there is no Tauri runtime: every helper
// here degrades to a no-op / null and the frontend talks to an already
// running `spanstack studio` backend instead. In desktop mode the Rust side
// spawns `spanstack studio` as a sidecar on a free loopback port with a
// generated per-launch token and returns its URL (see src-tauri/src/lib.rs).
//
// The webview is deliberately NOT granted shell execution: spawning is
// done by the Rust `studio_start` command with a fixed argument shape.
// @tauri-apps/plugin-shell is a dependency for future, capability-scoped
// use only (see src-tauri/capabilities/default.json).

import { setStudioConnection } from "./api";

export interface StudioBackendInfo {
  url: string;
  port: number;
  token: string;
  workspace: string;
}

export function isTauri(): boolean {
  return "__TAURI_INTERNALS__" in window;
}

async function invoke<T>(command: string, args?: Record<string, unknown>): Promise<T> {
  const { invoke: tauriInvoke } = await import("@tauri-apps/api/core");
  return tauriInvoke<T>(command, args);
}

/**
 * Desktop mode: start (or reuse) the backend sidecar and point the API
 * client at it. Returns null outside Tauri or if startup failed, in
 * which case the caller falls back to env/same-origin resolution.
 */
export class DesktopBackendError extends Error {}

export async function startDesktopBackend(
  workspace?: string,
): Promise<StudioBackendInfo | null> {
  if (!isTauri()) return null;
  try {
    const info = await invoke<StudioBackendInfo>("studio_start", { workspace });
    setStudioConnection(info.url, info.token);
    return info;
  } catch (error) {
    // Surface the Rust-side reason (CLI missing, backend exited, ...)
    // instead of silently falling back to the shell origin.
    throw new DesktopBackendError(
      typeof error === "string" ? error : String(error),
    );
  }
}

export async function stopDesktopBackend(): Promise<void> {
  if (!isTauri()) return;
  try {
    await invoke<void>("studio_stop");
  } catch {
    /* backend may already be gone */
  }
}

export async function desktopBackendStatus(): Promise<StudioBackendInfo | null> {
  if (!isTauri()) return null;
  try {
    return await invoke<StudioBackendInfo | null>("studio_status");
  } catch {
    return null;
  }
}

/** Native folder picker (desktop only); null in web mode or on cancel. */
export async function pickWorkspaceFolder(): Promise<string | null> {
  if (!isTauri()) return null;
  try {
    return await invoke<string | null>("open_workspace");
  } catch (error) {
    console.error("Folder picker failed:", error);
    return null;
  }
}
