# Spanstack Studio — Milestone 7 Foundation

**Build Anything. Connect Everything.**

Spanstack Studio is the development environment for the ecosystem (brief
Part 11). Milestone 7 delivers the foundation in two forms that share
one backend:

1. **Web mode (runnable now, tested)** — `spanstack studio` serves a
   complete IDE in the browser from the framework itself. Zero install
   beyond Spanstack; no Node build step.
2. **Desktop shell (source only, NOT verified)** — `apps/studio/` holds
   a Tauri 2 + React + TypeScript + Tailwind + Monaco application that
   spawns the same `spanstack studio` backend as a sidecar. It could not
   be compiled in the build environment (no display, no
   WebKitGTK/GTK, no cargo-tauri, no npm install), so **no desktop
   binary exists yet** and the shell is marked
   **DESKTOP-BUILD-NOT-VERIFIED** until built on a desktop machine.
   See `apps/studio/README.md` for per-OS prerequisites and build
   steps.

## Web mode quickstart

```bash
uv sync
uv run spanstack studio --workspace examples/blog
# Spanstack Studio running at http://127.0.0.1:8765/?token=<per-launch token>
```

Open the printed URL. Options: `--port`, `--host` (default
`127.0.0.1`), `--workspace PATH` (default current directory),
`--no-open`, `--token VALUE` (default: generate one; the Tauri shell
passes its own).

### What works in web mode

- **Project explorer** — recursive tree (`.git`, `node_modules`,
  `.venv`, `target`, `__pycache__`, `dist`, `.spans` ignored), create
  files, live refresh on filesystem changes (polling watcher →
  `/ws/events`).
- **Editor** — tabs with dirty markers, line numbers, syntax
  highlighting (Spanstack/Python/JS/TS + friends), breakpoint gutter,
  diagnostics/problems panel, completion (Ctrl+Space), go-to-definition
  (F12), format command, theme (dark Midnight Navy / light) and font
  size settings persisted to `.spanstack/studio.json`.
- **Search** — workspace find (regex/case/whole-word), replace-all
  with undo.
- **Terminal** — real PTY shell (Linux) in the workspace directory
  over `/ws/terminal`, multiple sessions, resize, Ctrl+C, restart.
- **Tasks** — run `spanstack test` / `doctor` / `routes` (argv presets,
  no shell) with streamed output and cancel.
- **Logs** — structured log store with level/source/text filters,
  streamed live.
- **Git** — branch + ahead/behind, staged/unstaged/untracked, diff
  view, stage/unstage, commit, branch list/switch, recent log
  (backend also: discard with confirmation, branch create, stash,
  blame).
- **Debugger (.spans)** — gutter breakpoints, launch current file,
  continue/step over/into/out/pause/stop, call stack, locals,
  evaluate expressions. Implemented via an interpreter debug hook;
  pause/stop take effect at the next Spanstack statement. **Python
  debugging is PLANNED** — launching a `.py` file is an explicit
  error, not a fake session.
- **Command palette** — Ctrl+P quick open (fuzzy), Ctrl+Shift+P
  commands, Ctrl+S save, Ctrl+` toggle panel.

### Backend APIs

All `/api/*` and `/ws/*` require the per-launch token
(`X-Studio-Token` header or `?token=`); unauthenticated API calls get
`401 {"error":"unauthorized"}`, websocket handshakes close with code
1008. Paths are workspace-relative POSIX; positions are 1-based.

| Area | Endpoints |
| --- | --- |
| Info/settings | `GET /api/studio/info`, `GET /api/studio/recent`, `GET/PUT /api/settings` |
| Files | `GET /api/files/tree`, `GET /api/files/read`, `POST /api/files/write|create|rename|delete` |
| Search | `GET /api/search`, `POST /api/search/replace`, `POST /api/search/undo` |
| Editor | `POST /api/editor/diagnostics|completion|hover|definition|format`, `GET /api/editor/symbols` |
| Logs/tasks | `GET/POST /api/logs`, `POST /api/tasks/run`, `GET /api/tasks[/{id}]`, `POST /api/tasks/{id}/cancel` |
| Git | `GET /api/git/status|diff|log|branches|stash|blame`, `POST /api/git/stage|unstage|discard|commit|branch|switch|stash` |
| Visual (M8) | `GET /api/visual/components`, project/page/patch/history/generate/export/import/assets routes — see [visual-builder.md](visual-builder.md) |
| Websockets | `/ws/terminal`, `/ws/events` (file/log/task), `/ws/debug` |

Diagnostics come from the real checkers: `spanstack check` pipeline for
`.spans`, `compile()` (+ Ruff when on PATH) for Python, JSON/TOML
parsers. Formatting uses `ruff format` for Python when available;
`.spans` formatting is trailing-whitespace/final-newline only (no
Spanstack formatter exists yet — PLANNED).

## LSP server

```bash
uv run spanstack lsp    # JSON-RPC over stdio, Content-Length framing
```

`packages/spanstack-lsp` implements initialize/initialized/shutdown/exit,
full-sync didOpen/didChange/didSave/didClose with publishDiagnostics
(Spanstack, Python, JSON, TOML), completion, hover, definition,
documentSymbol (flat `SymbolInformation[]`) and formatting, reusing
the Studio editor services (dependency direction: lsp → studio).

Generic editor setup (any LSP client): command `spanstack`, args
`["lsp"]`, file types `spanstack` (`.spans`), `python`, `json`, `toml`.
For VS Code, use a generic LSP client extension with that command;
a dedicated Spanstack extension is PLANNED.

## Desktop shell (`apps/studio/`)

Tauri 2 (Rust) + React 18 + TypeScript + Vite + Tailwind + Monaco,
brand theme (Midnight Navy `#101426`, Indigo `#6366F1`, Violet
`#8B5CF6`, Cyan `#06B6D4`, Space Grotesk/Inter/JetBrains Mono),
Connected-S logo, Monaco Monarch tokenizer for `.spans` with
backend completion/hover/diagnostics providers. The shell spawns
exactly `spanstack studio --port <free> --workspace <path> --token
<token>` (argv only), health-checks it, and kills it on exit;
capabilities are least-privilege (shell execute scoped to that one
command shape; no fs/dialog/http plugins).

**Status: DESKTOP-BUILD-NOT-VERIFIED.** Source was validated offline
(JSON/TOML parse, config syntax, import resolution); it was not
npm-installed, type-checked with `tsc`, bundled, or cargo-built.
Bundle icons must be generated (`npm run tauri -- icon …`) before
bundling. Prerequisites and steps: `apps/studio/README.md`.

Foundation limits of the desktop frontend: line-based terminal
rendering with ANSI stripping (not xterm.js VT emulation), no
folder-picker dialog yet, Monaco core worker only.

## Security model

- Studio binds **127.0.0.1 by default** and requires a per-launch
  random token for every API/websocket. Treat the token URL like a
  password: anyone with it gets file write, terminal and git access
  **as your user** inside the workspace. Do not expose `--host
  0.0.0.0` on untrusted networks; there is no TLS or multi-user auth
  in the foundation.
- All file paths are confined to the workspace: `..`, absolute
  escapes and symlink escapes are rejected (tested).
- Git and task execution use argv arrays (no shell interpolation);
  task presets are fixed; discard requires explicit confirmation.
- The static UI shell (`/`, `/static/*`) is unauthenticated but
  contains no workspace data; everything data-bearing needs the token.
