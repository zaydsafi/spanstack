import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Tauri CLI sets TAURI_ENV_* when it drives Vite. Read them without
// requiring @types/node in this config's type-check.
const tauriEnv =
  (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env ?? {};

// Tauri-friendly Vite config (see https://v2.tauri.app/start/frontend/vite/).
// The Studio backend (`spanstack studio`) is a separate loopback process; in
// browser dev mode point the frontend at it with VITE_STUDIO_URL /
// VITE_STUDIO_TOKEN (see README.md). No proxy is configured on purpose:
// the API client talks to the backend origin directly so the same build
// works in web mode, Vite dev mode, and inside the Tauri webview.
export default defineConfig({
  plugins: [react()],
  // Tauri expects a fixed dev port and must not have its terminal cleared.
  clearScreen: false,
  server: {
    port: 1420,
    strictPort: true,
    host: "127.0.0.1",
  },
  preview: {
    port: 1420,
    strictPort: true,
    host: "127.0.0.1",
  },
  // Expose Tauri's own env vars (TAURI_ENV_*) alongside VITE_* vars.
  envPrefix: ["VITE_", "TAURI_ENV_"],
  build: {
    // Tauri webviews: WebView2 (Chromium), WKWebView, WebKitGTK.
    target: tauriEnv.TAURI_ENV_PLATFORM === "windows" ? "chrome105" : "safari13",
    minify: tauriEnv.TAURI_ENV_DEBUG ? false : "esbuild",
    sourcemap: Boolean(tauriEnv.TAURI_ENV_DEBUG),
    chunkSizeWarningLimit: 4000,
  },
});
