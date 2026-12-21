# Spanstack Studio — desktop app

> **Build Anything. Connect Everything.**

Tauri 2 + React 18 + Monaco desktop shell for Spanstack Studio
(Milestone 7 Studio Foundation; framework `0.11.0-alpha` since Milestone 11).
Connected-S logo: `../../assets/spanstack-logo.svg` (copied to
`src/assets/spanstack-logo.svg` for the frontend).

## Status: DESKTOP-BUILD-NOT-VERIFIED

This is **source structured to build on a desktop machine**. No desktop
binary exists, and none was produced or tested for this milestone. The
development VM used to write this source cannot build it, exactly
because:

- **No display** — no windowing system to run or smoke-test a GUI app.
- **No WebKitGTK / GTK** — Tauri's Linux webview stack
  (`webkit2gtk-4.1`, `gtk3`, …) is not installed, so the Rust shell
  cannot link.
- **No `cargo-tauri`** — the Tauri CLI is not installed on the VM
  (it is declared as the `@tauri-apps/cli` devDependency instead, so
  `npm run tauri …` provides it after `npm install` on a desktop).
- **npm installs not assumed/performed** — dependencies are pinned in
  `package.json`, but `node_modules` was never installed on the VM, so
  the frontend was not type-checked or bundled there either.

What *was* verified offline: JSON/TOML config files parse, JS config
syntax, and source-level sanity checks. Everything else — TypeScript
compilation, Vite bundling, Rust compilation, window rendering, the
sidecar spawn — is **unproven until someone runs the steps below on a
desktop machine** and reports back.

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
- Known hardening TODO before a public release: on non-Unix the token
  generator falls back to a time/pid hash (Unix reads `/dev/urandom`);
  swap in a CSPRNG crate. The app identifier
  `com.hasastech.spanstack-studio` is **provisional**.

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

# Generate bundle icons once (see src-tauri/icons/README.md):
#   npm run tauri -- icon /path/to/spanstack-1024.png

npm run tauri dev     # dev window + Vite dev server on 127.0.0.1:1420
npm run tauri build   # release bundle for the host OS
```

`tauri build` produces installers under
`src-tauri/target/release/bundle/`. Until icons are generated it will
fail at the bundling step — expected, see `src-tauri/icons/README.md`.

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
    icons/                generation instructions (no binaries committed)
```

## Foundation limits (honest list)

- **Not built or run anywhere yet** — see the status block above.
- Terminal rendering is line-based plain text with ANSI stripping,
  not a full VT emulator (xterm.js is a later milestone); the
  `/ws/terminal` protocol already carries input/output/resize shapes.
- No folder-picker dialog (least-privilege decision): launch from the
  workspace directory, or pass `workspace` to `studio_start`. Planned:
  `tauri-plugin-dialog` with a scoped `dialog:allow-open`.
- Monaco ships only the core editor worker; TypeScript/JSON/CSS
  language services are not bundled — Spanstack intelligence is
  backend-driven.
- No auto-update, code signing, or notarization configuration yet.
- The backend must accept `--token` (the shell also sets
  `SPANSTACK_STUDIO_TOKEN`); if a backend build only mints its own token,
  `studio_start`'s health check passes but API calls will 401 — align
  the backend CLI with this contract.
