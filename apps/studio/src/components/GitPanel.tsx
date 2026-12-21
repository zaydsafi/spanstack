import { useCallback, useEffect, useState } from "react";
import { gitApi } from "../lib/api";
import type { GitStatus } from "../lib/types";

interface Props {
  onOpenFile(path: string): void;
  onStatusChange(status: GitStatus | null): void;
  refreshSignal: number;
}

export default function GitPanel({ onOpenFile, onStatusChange, refreshSignal }: Props) {
  const [status, setStatus] = useState<GitStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState("");
  const [diff, setDiff] = useState<{ path: string; text: string } | null>(null);
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const next = await gitApi.status();
      setStatus(next);
      onStatusChange(next);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      onStatusChange(null);
    }
  }, [onStatusChange]);

  useEffect(() => {
    void refresh();
  }, [refresh, refreshSignal]);

  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await fn();
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const showDiff = async (path: string, staged: boolean) => {
    try {
      const result = await gitApi.diff(path, staged);
      setDiff({ path, text: result.diff || "(no diff)" });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const staged = status?.files.filter((f) => f.staged) ?? [];
  const unstaged = status?.files.filter((f) => !f.staged) ?? [];

  const fileRow = (path: string, code: string, isStaged: boolean) => (
    <div key={`${isStaged ? "s" : "u"}-${path}`} className="group flex items-center gap-2 rounded px-2 py-1 text-[13px] hover:bg-spanstack-panel2">
      <span className={`w-6 shrink-0 font-mono text-xs ${code.includes("?") ? "text-spanstack-cyan" : code.includes("D") ? "text-red-300" : "text-amber-300"}`}>
        {code.trim() || "M"}
      </span>
      <button type="button" onClick={() => void showDiff(path, isStaged)} className="min-w-0 flex-1 truncate text-left text-spanstack-cloud/90" title={path}>
        {path}
      </button>
      <button type="button" title="Open file" onClick={() => onOpenFile(path)} className="rounded px-1 text-spanstack-slate opacity-0 hover:text-spanstack-cloud group-hover:opacity-100">↗</button>
      <button
        type="button"
        disabled={busy}
        title={isStaged ? "Unstage" : "Stage"}
        onClick={() => void act(() => (isStaged ? gitApi.unstage([path]) : gitApi.stage([path])))}
        className="rounded px-1 text-spanstack-slate opacity-0 hover:text-spanstack-cloud group-hover:opacity-100 disabled:opacity-40"
      >
        {isStaged ? "−" : "+"}
      </button>
    </div>
  );

  return (
    <section aria-label="Source Control" className="flex min-h-0 flex-1 flex-col">
      <header className="flex items-center justify-between px-3 pb-1 pt-3">
        <h2 className="font-heading text-[11px] font-semibold uppercase tracking-widest text-spanstack-slate">
          Source Control
        </h2>
        <button type="button" title="Refresh" onClick={() => void refresh()} className="rounded px-1.5 text-spanstack-slate hover:bg-spanstack-panel2 hover:text-spanstack-cloud">↻</button>
      </header>
      <div className="px-3 pb-2 text-[13px] text-spanstack-cloud/90">
        <span aria-hidden className="text-spanstack-violet">⑂ </span>
        {status?.branch ?? "—"}
        {status?.ahead ? <span className="text-spanstack-slate"> ↑{status.ahead}</span> : null}
        {status?.behind ? <span className="text-spanstack-slate"> ↓{status.behind}</span> : null}
      </div>
      <div className="px-3 pb-2">
        <input
          value={message}
          onChange={(e) => setMessage(e.target.value)}
          placeholder="Commit message"
          aria-label="Commit message"
          className="w-full rounded border border-spanstack-border bg-spanstack-navy px-2 py-1.5 text-[13px] text-spanstack-cloud outline-none placeholder:text-spanstack-slate focus:border-spanstack-indigo"
        />
        <button
          type="button"
          disabled={busy || !message.trim() || staged.length === 0}
          onClick={() =>
            void act(async () => {
              await gitApi.commit(message.trim());
              setMessage("");
            })
          }
          className="mt-2 w-full rounded bg-spanstack-indigo px-3 py-1.5 text-[13px] font-medium text-white transition-colors hover:bg-spanstack-violet disabled:cursor-not-allowed disabled:opacity-40"
        >
          Commit{staged.length ? ` (${staged.length} staged)` : ""}
        </button>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-1 pb-3">
        {error && <p className="px-2 py-1 text-[13px] text-red-300">{error}</p>}
        {status && status.files.length === 0 && !error && (
          <p className="px-2 py-1 text-[13px] text-spanstack-slate">Working tree clean.</p>
        )}
        {staged.length > 0 && (
          <>
            <h3 className="px-2 pb-1 pt-2 text-[11px] font-semibold uppercase tracking-widest text-spanstack-slate">Staged</h3>
            {staged.map((f) => fileRow(f.path, f.status, true))}
          </>
        )}
        {unstaged.length > 0 && (
          <>
            <h3 className="px-2 pb-1 pt-2 text-[11px] font-semibold uppercase tracking-widest text-spanstack-slate">Changes</h3>
            {unstaged.map((f) => fileRow(f.path, f.status, false))}
          </>
        )}
        {diff && (
          <div className="mt-3 border-t border-spanstack-border px-2 pt-2">
            <div className="flex items-center justify-between text-xs text-spanstack-slate">
              <span className="truncate font-mono">{diff.path}</span>
              <button type="button" onClick={() => setDiff(null)} className="rounded px-1 hover:text-spanstack-cloud">×</button>
            </div>
            <pre className="mt-1 max-h-64 overflow-auto whitespace-pre-wrap font-mono text-[11.5px] leading-4 text-spanstack-cloud/85">
              {diff.text}
            </pre>
          </div>
        )}
      </div>
    </section>
  );
}
