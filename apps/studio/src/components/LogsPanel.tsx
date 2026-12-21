import { useCallback, useEffect, useState } from "react";
import { logsApi } from "../lib/api";
import { connectStudioSocket } from "../lib/ws";
import type { LogEntry } from "../lib/types";

const LEVEL_CLASS: Record<LogEntry["level"], string> = {
  debug: "text-spanstack-slate",
  info: "text-spanstack-cyan",
  warning: "text-amber-300",
  error: "text-red-300",
};

/** Backend logs: initial fetch from /api/logs, live append via /ws/events. */
export default function LogsPanel({ active }: { active: boolean }) {
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState("");

  const refresh = useCallback(async () => {
    try {
      const { logs: fetched } = await logsApi.list(300);
      setLogs(fetched);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    if (!active) return;
    void refresh();
    const socket = connectStudioSocket("/ws/events", {
      onMessage: (message) => {
        if (message.type === "log" && message.entry) {
          setLogs((prev) => [...prev.slice(-499), message.entry as LogEntry]);
        }
      },
    });
    return () => socket.close();
  }, [active, refresh]);

  const visible = filter
    ? logs.filter((l) => `${l.source} ${l.message}`.toLowerCase().includes(filter.toLowerCase()))
    : logs;

  return (
    <div className="flex min-h-0 flex-1 flex-col bg-spanstack-navy">
      <div className="flex items-center gap-2 px-3 py-1.5">
        <input
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
          placeholder="Filter logs…"
          aria-label="Filter logs"
          className="w-56 rounded border border-spanstack-border bg-spanstack-panel px-2 py-1 text-xs text-spanstack-cloud outline-none placeholder:text-spanstack-slate focus:border-spanstack-indigo"
        />
        <button type="button" onClick={() => void refresh()} className="rounded px-1.5 text-xs text-spanstack-slate hover:bg-spanstack-panel2 hover:text-spanstack-cloud">
          ↻ Refresh
        </button>
        <button type="button" onClick={() => setLogs([])} className="rounded px-1.5 text-xs text-spanstack-slate hover:bg-spanstack-panel2 hover:text-spanstack-cloud">
          Clear
        </button>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-3 pb-2 font-mono text-[12px] leading-5">
        {error && <p className="text-red-300">{error}</p>}
        {visible.length === 0 && !error && <p className="text-spanstack-slate">No log entries.</p>}
        {visible.map((entry, i) => (
          <div key={`${entry.timestamp}-${i}`} className="flex gap-2">
            <span className="shrink-0 text-spanstack-slate">{entry.timestamp}</span>
            <span className={`w-14 shrink-0 uppercase ${LEVEL_CLASS[entry.level]}`}>{entry.level}</span>
            <span className="shrink-0 text-spanstack-violet">[{entry.source}]</span>
            <span className="whitespace-pre-wrap text-spanstack-cloud/90">{entry.message}</span>
          </div>
        ))}
      </div>
    </div>
  );
}
