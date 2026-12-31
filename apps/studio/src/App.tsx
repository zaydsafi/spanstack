import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import ActivityBar from "./components/ActivityBar";
import CommandPalette, { type PaletteCommand } from "./components/CommandPalette";
import DebugPanel from "./components/DebugPanel";
import EditorTabs from "./components/EditorTabs";
import Explorer from "./components/Explorer";
import GitPanel from "./components/GitPanel";
import LogsPanel from "./components/LogsPanel";
import MonacoEditor from "./components/MonacoEditor";
import ProblemsPanel from "./components/ProblemsPanel";
import StatusBar from "./components/StatusBar";
import TerminalPanel from "./components/TerminalPanel";
import { editorApi, filesApi, studioBaseUrl } from "./lib/api";
import { isTauri, pickWorkspaceFolder, startDesktopBackend } from "./lib/tauri";
import {
  languageForPath,
  type Diagnostic,
  type FileNode,
  type GitStatus,
  type OpenTab,
  type PanelTab,
  type SidebarView,
} from "./lib/types";
import logoUrl from "./assets/spanstack-logo.svg";
import {
  DEFAULT_LOCALE,
  LOCALE_LABELS,
  SUPPORTED_LOCALES,
  applyLocale,
  type Locale,
} from "./lib/locale";

export default function App() {
  const [view, setView] = useState<SidebarView>("explorer");
  const [panel, setPanel] = useState<PanelTab>("terminal");
  const [panelOpen, setPanelOpen] = useState(true);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [locale, setLocale] = useState<Locale>(DEFAULT_LOCALE);

  const [rootName, setRootName] = useState("");
  const [tree, setTree] = useState<FileNode[]>([]);
  const [treeLoading, setTreeLoading] = useState(true);
  const [treeError, setTreeError] = useState<string | null>(null);

  const [tabs, setTabs] = useState<OpenTab[]>([]);
  const [activePath, setActivePath] = useState<string | null>(null);
  const [diagnosticsByPath, setDiagnosticsByPath] = useState<Record<string, Diagnostic[]>>({});
  const [cursor, setCursor] = useState({ line: 1, column: 1 });
  const [gitStatus, setGitStatus] = useState<GitStatus | null>(null);
  const [gitRefresh, setGitRefresh] = useState(0);
  const [notice, setNotice] = useState<string | null>(null);
  const [backendLabel, setBackendLabel] = useState("backend: connecting…");
  const diagnosticsTimer = useRef<number | undefined>(undefined);

  const activeTab = tabs.find((t) => t.path === activePath) ?? null;
  const allDiagnostics = useMemo(
    () => Object.values(diagnosticsByPath).flat(),
    [diagnosticsByPath],
  );

  const loadTree = useCallback(async () => {
    setTreeLoading(true);
    try {
      const { root, tree: fetched } = await filesApi.tree();
      setRootName(root.split(/[\\/]/).filter(Boolean).pop() ?? root);
      setTree(fetched);
      setTreeError(null);
      setBackendLabel(`backend: ${studioBaseUrl()}`);
    } catch (e) {
      setTreeError(e instanceof Error ? e.message : String(e));
      setBackendLabel("backend: unreachable");
    } finally {
      setTreeLoading(false);
    }
  }, []);

  // Desktop mode: spawn the backend sidecar first, then load. In web /
  // Vite dev mode startDesktopBackend() is a no-op and the already
  // running `spanstack studio` backend is used.
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        await startDesktopBackend();
      } catch (e) {
        if (!cancelled) {
          const message = e instanceof Error ? e.message : String(e);
          setTreeError(message);
          setNotice(message);
          setBackendLabel("backend: not started");
          setTreeLoading(false);
        }
        return;
      }
      if (!cancelled) await loadTree();
    })();
    return () => {
      cancelled = true;
    };
  }, [loadTree]);

  const runDiagnostics = useCallback((path: string, content: string) => {
    window.clearTimeout(diagnosticsTimer.current);
    diagnosticsTimer.current = window.setTimeout(() => {
      editorApi
        .diagnostics(path, content)
        .then(({ diagnostics }) =>
          setDiagnosticsByPath((prev) => ({ ...prev, [path]: diagnostics })),
        )
        .catch(() => {
          /* backend offline: keep previous diagnostics */
        });
    }, 400);
  }, []);

  const openFile = useCallback(
    async (path: string) => {
      setActivePath(path);
      setView((v) => (v === "debug" ? v : "explorer"));
      if (tabs.some((t) => t.path === path)) return;
      try {
        const file = await filesApi.read(path);
        const tab: OpenTab = {
          path: file.path,
          content: file.content,
          language: file.language ?? languageForPath(file.path),
          dirty: false,
          revision: file.revision,
        };
        setTabs((prev) => (prev.some((t) => t.path === path) ? prev : [...prev, tab]));
        runDiagnostics(file.path, file.content);
      } catch (e) {
        setNotice(e instanceof Error ? e.message : String(e));
      }
    },
    [tabs, runDiagnostics],
  );

  const closeTab = useCallback(
    (path: string) => {
      const tab = tabs.find((t) => t.path === path);
      if (tab?.dirty && !window.confirm(`${path} has unsaved changes. Close anyway?`)) return;
      setTabs((prev) => {
        const next = prev.filter((t) => t.path !== path);
        if (activePath === path) {
          setActivePath(next.length ? next[next.length - 1].path : null);
        }
        return next;
      });
      setDiagnosticsByPath((prev) => {
        const { [path]: _removed, ...rest } = prev;
        return rest;
      });
    },
    [tabs, activePath],
  );

  const handleChange = useCallback(
    (path: string, content: string) => {
      setTabs((prev) =>
        prev.map((t) => (t.path === path ? { ...t, content, dirty: true } : t)),
      );
      runDiagnostics(path, content);
    },
    [runDiagnostics],
  );

  const saveFile = useCallback(
    async (path: string) => {
      const tab = tabs.find((t) => t.path === path);
      if (!tab) return;
      try {
        const result = await filesApi.write(path, tab.content, tab.revision);
        setTabs((prev) =>
          prev.map((t) =>
            t.path === path ? { ...t, dirty: false, revision: result.revision ?? t.revision } : t,
          ),
        );
        setNotice(`Saved ${path}`);
        setGitRefresh((n) => n + 1);
        runDiagnostics(path, tab.content);
      } catch (e) {
        setNotice(e instanceof Error ? e.message : String(e));
      }
    },
    [tabs, runDiagnostics],
  );

  const createEntry = useCallback(
    async (path: string, kind: "file" | "directory") => {
      try {
        await filesApi.create(path, kind);
        await loadTree();
        if (kind === "file") await openFile(path);
      } catch (e) {
        setNotice(e instanceof Error ? e.message : String(e));
      }
    },
    [loadTree, openFile],
  );

  const openWorkspaceFolder = useCallback(async () => {
    const folder = await pickWorkspaceFolder();
    if (!folder) return;
    try {
      await startDesktopBackend(folder);
    } catch (e) {
      setNotice(
        e instanceof Error
          ? e.message
          : "Could not start the Studio backend for that folder.",
      );
      return;
    }
    setTabs([]);
    setActivePath(null);
    setDiagnosticsByPath({});
    setGitStatus(null);
    await loadTree();
    setNotice(`Opened workspace ${folder}`);
  }, [loadTree]);

  const onGitStatus = useCallback((status: GitStatus | null) => setGitStatus(status), []);

  const commands: PaletteCommand[] = useMemo(
    () => [
      {
        id: "save",
        label: "File: Save",
        hint: "Ctrl/Cmd+S",
        run: () => activePath && void saveFile(activePath),
      },
      { id: "refresh-tree", label: "Explorer: Refresh", run: () => void loadTree() },
      {
        id: "open-folder",
        label: "File: Open Folder…",
        run: () => void openWorkspaceFolder(),
      },
      { id: "view-explorer", label: "View: Explorer", run: () => setView("explorer") },
      { id: "view-git", label: "View: Source Control", run: () => setView("git") },
      { id: "view-debug", label: "View: Run and Debug", run: () => setView("debug") },
      {
        id: "panel-terminal",
        label: "View: Terminal",
        run: () => {
          setPanel("terminal");
          setPanelOpen(true);
        },
      },
      {
        id: "panel-problems",
        label: "View: Problems",
        run: () => {
          setPanel("problems");
          setPanelOpen(true);
        },
      },
      {
        id: "panel-logs",
        label: "View: Logs",
        run: () => {
          setPanel("logs");
          setPanelOpen(true);
        },
      },
      {
        id: "panel-toggle",
        label: "View: Toggle Bottom Panel",
        run: () => setPanelOpen((v) => !v),
      },
    ],
    [activePath, saveFile, loadTree, openWorkspaceFolder],
  );

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((v) => !v);
      }
      if ((e.ctrlKey || e.metaKey) && e.key === "`") {
        e.preventDefault();
        setPanel("terminal");
        setPanelOpen((v) => !v);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(null), 4000);
    return () => window.clearTimeout(timer);
  }, [notice]);

  const panelTabs: { id: PanelTab; label: string }[] = [
    { id: "terminal", label: "Terminal" },
    { id: "problems", label: `Problems${allDiagnostics.length ? ` (${allDiagnostics.length})` : ""}` },
    { id: "logs", label: "Logs" },
    { id: "debug", label: "Debug" },
  ];

  return (
    <div className="flex h-full flex-col bg-spanstack-navy text-spanstack-cloud">
      <div className="flex min-h-0 flex-1">
        <ActivityBar
          view={view}
          onChange={setView}
          onCommandPalette={() => setPaletteOpen(true)}
          gitChangeCount={gitStatus?.files.length ?? 0}
        />

        <aside className="flex w-64 shrink-0 flex-col border-r border-spanstack-border bg-spanstack-panel">
          {view === "explorer" && (
            <Explorer
              rootName={rootName}
              tree={tree}
              activePath={activePath}
              loading={treeLoading}
              error={treeError}
              onOpenFile={(p) => void openFile(p)}
              onRefresh={() => void loadTree()}
              onCreate={(p, kind) => void createEntry(p, kind)}
            />
          )}
          {view === "git" && (
            <GitPanel
              onOpenFile={(p) => void openFile(p)}
              onStatusChange={onGitStatus}
              refreshSignal={gitRefresh}
            />
          )}
          {view === "debug" && <DebugPanel activePath={activePath} />}
        </aside>

        <main className="flex min-w-0 flex-1 flex-col">
          <EditorTabs
            tabs={tabs}
            activePath={activePath}
            onSelect={setActivePath}
            onClose={closeTab}
          />
          {activeTab ? (
            <MonacoEditor
              tab={activeTab}
              diagnostics={diagnosticsByPath[activeTab.path] ?? []}
              onChange={handleChange}
              onSave={(p) => void saveFile(p)}
              onCursor={(line, column) => setCursor({ line, column })}
            />
          ) : (
            <div className="flex min-h-0 flex-1 flex-col items-center justify-center gap-3 px-6 text-center">
              <img src={logoUrl} alt="" className="h-20 w-20 rounded-2xl opacity-90" />
              <h1 className="font-heading text-2xl font-semibold">Spanstack Studio</h1>
              <p className="text-sm text-spanstack-slate">Build Anything. Connect Everything.</p>
              <label className="text-sm text-spanstack-slate">
                Language{" "}
                <select
                  aria-label="Language"
                  value={locale}
                  onChange={(e) => setLocale(applyLocale(e.target.value))}
                  className="rounded border border-spanstack-border bg-spanstack-panel px-1.5 py-0.5"
                >
                  {SUPPORTED_LOCALES.map((loc) => (
                    <option key={loc} value={loc}>
                      {LOCALE_LABELS[loc]}
                    </option>
                  ))}
                </select>
              </label>
              <p className="max-w-md text-sm text-spanstack-slate">
                Open a file from the Explorer, or press{" "}
                <kbd className="rounded border border-spanstack-border bg-spanstack-panel px-1.5 py-0.5 font-mono text-xs text-spanstack-cloud">
                  Ctrl/Cmd+K
                </kbd>{" "}
                for the command palette.
              </p>
              {isTauri() && (
                <button
                  type="button"
                  onClick={() => void openWorkspaceFolder()}
                  className="rounded-lg bg-spanstack-indigo px-4 py-2 text-sm font-semibold text-white hover:bg-spanstack-violet"
                >
                  Open Folder…
                </button>
              )}
              {treeError && <p className="max-w-md text-sm text-red-300">{treeError}</p>}
            </div>
          )}

          {panelOpen && (
            <section
              aria-label="Bottom panel"
              className="flex h-56 shrink-0 flex-col border-t border-spanstack-border bg-spanstack-panel"
            >
              <div className="flex items-center gap-1 px-2 pt-1">
                {panelTabs.map((t) => (
                  <button
                    key={t.id}
                    type="button"
                    onClick={() => setPanel(t.id)}
                    aria-pressed={panel === t.id}
                    className={`rounded-t px-3 py-1 text-[11px] font-semibold uppercase tracking-widest ${
                      panel === t.id
                        ? "bg-spanstack-navy text-spanstack-cyan shadow-[inset_0_2px_0_#06B6D4]"
                        : "text-spanstack-slate hover:text-spanstack-cloud"
                    }`}
                  >
                    {t.label}
                  </button>
                ))}
                <button
                  type="button"
                  title="Close panel"
                  onClick={() => setPanelOpen(false)}
                  className="ml-auto rounded px-1.5 text-spanstack-slate hover:text-spanstack-cloud"
                >
                  ×
                </button>
              </div>
              {panel === "terminal" && <TerminalPanel active={panelOpen} />}
              {panel === "problems" && (
                <ProblemsPanel diagnostics={allDiagnostics} onOpen={(p) => void openFile(p)} />
              )}
              {panel === "logs" && <LogsPanel active={panelOpen} />}
              {panel === "debug" && <DebugPanel activePath={activePath} compact />}
            </section>
          )}
        </main>
      </div>

      {notice && (
        <div role="status" className="fixed bottom-10 right-4 z-40 max-w-sm rounded-lg border border-spanstack-border bg-spanstack-panel2 px-4 py-2 text-sm shadow-xl shadow-black/50">
          {notice}
        </div>
      )}

      <StatusBar
        branch={gitStatus?.branch ?? null}
        gitChangeCount={gitStatus?.files.length ?? 0}
        diagnostics={allDiagnostics}
        activePath={activePath}
        language={activeTab?.language ?? null}
        cursor={cursor}
        dirty={activeTab?.dirty ?? false}
        backend={backendLabel}
        onProblemsClick={() => {
          setPanel("problems");
          setPanelOpen(true);
        }}
      />

      <CommandPalette open={paletteOpen} commands={commands} onClose={() => setPaletteOpen(false)} />
    </div>
  );
}
