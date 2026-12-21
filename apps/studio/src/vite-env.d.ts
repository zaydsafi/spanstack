/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Studio backend base URL for Vite dev mode, e.g. http://127.0.0.1:8765 */
  readonly VITE_STUDIO_URL?: string;
  /** Per-launch backend token for Vite dev mode. Never commit a real one. */
  readonly VITE_STUDIO_TOKEN?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}

