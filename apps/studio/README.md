# Spanstack Studio — desktop app

> **Build Anything. Connect Everything.**

Tauri 2 + React 18 + Monaco desktop shell for Spanstack Studio
(framework `0.25.0-alpha`).
Connected-S logo: `../../assets/spanstack-logo.svg` (copied to
`src/assets/spanstack-logo.svg` for the frontend).

## Status: desktop bundles built in CI

Installers for **Windows (MSI/NSIS), macOS Intel + Apple Silicon
(DMG), and Linux (AppImage/DEB)** are built by GitHub Actions
(`.github/workflows/studio-desktop.yml`, manual run or `v*` tag) and
uploaded as workflow artifacts. Icons are committed
(`src-tauri/icons/`), the folder picker is native
(`tauri-plugin-dialog`, `dialog:allow-open` only), and the backend
token comes from the OS CSPRNG (`getrandom`) on every platform.

Verified locally: frontend type-check + Vite production build.
The Rust shell cannot compile on a headless VM without
WebKitGTK/GTK, so native compilation is proven by the CI matrix,
not locally. Bundles are **unsigned** (no code-signing/notarization
certificates yet): Windows SmartScreen and macOS Gatekeeper will
warn on first launch.

### Backend requirement (Windows setup)

Python alone is not enough — the Spanstack framework itself must be
installed (it is not on PyPI yet). From the framework zip:

```powershell
# unzip spanstack-0.25.0-alpha.zip, then in that folder:
py -m pip install -e .
spanstack --version
```

Then launch Spanstack Studio. The shell finds the backend even when
the per-user Python `Scripts` folder is not on the GUI PATH: it
searches PATH plus `%APPDATA%\Python\Python3xx\Scripts`,
`%LOCALAPPDATA%\Programs\Python\...\Scripts`, pipx/uv tool folders,
and falls back to `py -m spanstack_cli studio ...`. Set
`SPANSTACK_CLI` to an explicit `spanstack.exe` path to override.
If no backend can start, the app now shows the exact reason and
these install steps instead of a JSON parse error.

## Architecture

```
┌──────────────────────────── Spanstack Studio (desktop) ───────────────────────────┐
│  Tauri shell (src-tauri/, Rust)                                                │
│    studio_start ── spawns ──►  spanstack studio --port <free> --workspace <path>  │
│                                --token <per-launch token>   (sidecar process)  │
│  Webview: React + Monaco frontend (src/)                                       │
│    │  X-Studio-Token header / ?token= on websockets                            │
│    ▼                                                                           │
│  Studio backend on 127.0.0.1:<free port> — same contract as web mode:         │
│    /api/files/*  /api/editor/*  /api/git/*  /api/logs  /api/tasks/*            │
│    /ws/terminal  /ws/events  /ws/debug                                         │
└────────────────────────────────────────────────────────────────────────────────┘
```

- The desktop app is a thin shell: explorer, tabbed Monaco editor
  (with the Spanstack language: Monarch highlighting, brand theme,
  backend-driven completions/hover/diagnostics), terminal, logs,
  problems, git panel, debug panel, command palette, status bar.
- Editor intelligence comes from the backend (`/api/editor/*`), the
  same engine behind `spanstack lsp` (stdio JSON-RPC) for other editors.
- In **web mode** the backend serves this same frontend itself
  (`spanstack studio --port 8765 --workspace PATH`, token in the launch
  URL). The desktop shell only adds the native window and sidecar
  lifecycle; it does not fork the UI or the API.

## Security model

- Backend binds **127.0.0.1 only**, on a free port chosen at launch,
  and requires the **per-launch token** (`X-Studio-Token` header;
  `?token=` for websockets and the web-mode launch URL). The frontend
  strips the token from the address bar into `sessionStorage`; it is
  never put in `localStorage`.
- **Least-privilege capabilities** (`src-tauri/capabilities/default.json`):
  the webview gets core window/app APIs only — no filesystem, dialog,
  HTTP, or opener permissions. All file/git/terminal/debug access goes
  through the token-authenticated loopback backend, which confines
  paths to the workspace.
- The only process the shell spawns is the fixed command
  `spanstack studio --port <n> --workspace <path> --token <token>`
  (argv array, no shell string). The capability file additionally
  scopes any future frontend shell-plugin use to exactly that command
  shape; the foundation frontend does not use the shell plugin at all.
- CSP in `tauri.conf.json` allows connections only to `self` and
  `http://127.0.0.1:*` / `ws://127.0.0.1:*`. No external network
  assets or webfonts: brand fonts (Space Grotesk / Inter /
  JetBrains Mono) are named in font stacks with system fallbacks.
- The app identifier `com.hasastech.spanstack-studio` is
  **provisional** until name/trademark securing is done.

## Prerequisites (desktop machine)

Common: Node.js 18+ (for Vite 5 / Tauri CLI), Rust stable (rustup),
and the Spanstack CLI (`spanstack`) on `PATH` — the shell spawns
`spanstack studio` as its backend sidecar.

- **Windows**: Microsoft C++ Build Tools (MSVC) + WebView2 runtime
  (preinstalled on Windows 11 / current Windows 10).
- **macOS**: Xcode Command Line Tools (`xcode-select --install`).
- **Linux** (Debian/Ubuntu names): `libwebkit2gtk-4.1-dev`,
  `libgtk-3-dev`, `libayatana-appindicator3-dev`, `librsvg2-dev`,
  `patchelf`, plus `build-essential`, `curl`, `wget`, `file`,
  `libssl-dev`, `libxdo-dev`.

## Build & run

```sh
cd apps/studio
npm install

npm run tauri dev     # dev window + Vite dev server on 127.0.0.1:1420
npm run tauri build   # release bundle for the host OS
```

`tauri build` produces installers under
`src-tauri/target/release/bundle/`. CI builds all platforms:
Actions → Studio Desktop → Run workflow.

## Frontend-only development (no Tauri)

Run the backend and the Vite dev server side by side:

```sh
spanstack studio --port 8765 --workspace /path/to/project   # note its token
cd apps/studio
VITE_STUDIO_URL=http://127.0.0.1:8765 \
VITE_STUDIO_TOKEN=<token-from-backend> \
npm run dev        # http://127.0.0.1:1420
```

How the frontend finds the backend (`src/lib/api.ts`), in order:
desktop sidecar info from `studio_start` → `VITE_STUDIO_URL` /
`VITE_STUDIO_TOKEN` → `?token=` in the page URL (web mode) → same
origin, or `http://127.0.0.1:8765` when served by Vite on `:1420`.
Never commit a real token; it is per-launch by design.

## Layout

```
apps/studio/
  package.json            pinned deps (react 18.3.1, monaco 0.52.2, vite 5.4.11, …)
  vite.config.ts          Tauri-friendly (strictPort 1420, clearScreen false)
  tailwind.config.js      brand palette + font stacks
  index.html              title "Spanstack Studio", dark background
  src/
    main.tsx  App.tsx     layout: activity bar / sidebar / tabs+editor /
                          bottom panel (terminal·problems·logs·debug) / status bar
    components/           ActivityBar, Explorer, EditorTabs, MonacoEditor,
                          TerminalPanel, LogsPanel, ProblemsPanel, GitPanel,
                          DebugPanel, StatusBar, CommandPalette
    lib/                  api.ts (typed backend client + token handling),
                          ws.ts (websocket helpers), spanstackLanguage.ts
                          (Monarch tokenizer, theme, providers), tauri.ts
                          (sidecar bridge), types.ts
    assets/               spanstack-logo.svg (Connected-S)
  src-tauri/
    Cargo.toml            tauri 2 + shell plugin; standalone [workspace]
    src/lib.rs            studio_start/stop/status, open_workspace stub
    tauri.conf.json       productName "Spanstack Studio", 1440×900 dark window
    capabilities/         least-privilege permissions
    icons/                committed icon set (png/icns/ico)
```

## Foundation limits (honest list)

- Native shell compile/bundle is CI-proven per platform; GUI runtime
  behavior still needs a human pass on each OS.
- Terminal rendering is line-based plain text with ANSI stripping,
  not a full VT emulator (xterm.js is a later milestone); the
  `/ws/terminal` protocol already carries input/output/resize shapes.
- Folder picker is native (File: Open Folder… in the command
  palette, or the welcome-screen button); switching folders restarts
  the backend against the new workspace.
- Monaco ships only the core editor worker; TypeScript/JSON/CSS
  language services are not bundled — Spanstack intelligence is
  backend-driven.
- No auto-update (updater artifacts disabled), code signing, or
  notarization yet — bundles are unsigned.
- The backend must accept `--token` (the shell also sets
  `SPANSTACK_STUDIO_TOKEN`); if a backend build only mints its own token,
  `studio_start`'s health check passes but API calls will 401 — align
  the backend CLI with this contract.
