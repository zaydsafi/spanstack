import { useEffect, useRef, useState } from "react";
import { tasksApi } from "../lib/api";
import { connectStudioSocket, stripAnsi, type StudioSocket, type WsStatus } from "../lib/ws";
import type { StudioTask } from "../lib/types";

interface Props {
  activePath: string | null;
  /** Compact layout for the bottom panel; full layout for the sidebar. */
  compact?: boolean;
}

/**
 * Run & Debug: task runner (/api/tasks/*) plus the .spans debugger
 * channel (/ws/debug). Debugger protocol messages:
 *   client -> {type:"launch", path} {type:"continue"} {type:"stepOver"}
 *             {type:"stepIn"} {type:"stop"}
 *   server -> {type:"output", data} {type:"stopped", path, line}
 *             {type:"exited", code}
 */
export default function DebugPanel({ activePath, compact = false }: Props) {
  const [tasks, setTasks] = useState<StudioTask[]>([]);
  const [output, setOutput] = useState("");
  const [status, setStatus] = useState<WsStatus>("closed");
  const [stoppedAt, setStoppedAt] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const socketRef = useRef<StudioSocket | null>(null);

  useEffect(() => {
    tasksApi
      .list()
      .then(({ tasks: fetched }) => setTasks(fetched))
      .catch(() => setTasks([]));
  }, []);

  const ensureSocket = (): StudioSocket => {
    if (!socketRef.current) {
      socketRef.current = connectStudioSocket("/ws/debug", {
        reconnect: false,
        onStatus: setStatus,
        onMessage: (message) => {
          if (message.type === "output" && typeof message.data === "string") {
            setOutput((prev) => (prev + stripAnsi(message.data as string)).slice(-100_000));
          } else if (message.type === "stopped") {
            setStoppedAt(`${String(message.path ?? "")}:${String(message.line ?? "")}`);
          } else if (message.type === "exited") {
            setStoppedAt(null);
            setOutput((prev) => prev + `\n[process exited with code ${String(message.code ?? "?")}]\n`);
          }
        },
      });
    }
    return socketRef.current;
  };

  useEffect(
    () => () => {
      socketRef.current?.close();
      socketRef.current = null;
    },
    [],
  );

  const send = (message: { type: string; [k: string]: unknown }) => ensureSocket().send(message);

  const runTask = async (task: StudioTask) => {
    try {
      await tasksApi.run(task.id);
      setTasks((prev) => prev.map((t) => (t.id === task.id ? { ...t, running: true } : t)));
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const controls: { label: string; title: string; action(): void; disabled?: boolean }[] = [
    {
      label: "▷",
      title: activePath ? `Debug ${activePath}` : "Open a .spans file to debug",
      disabled: !activePath,
      action: () => {
        setOutput("");
        send({ type: "launch", path: activePath });
      },
    },
    { label: "⏵", title: "Continue", action: () => send({ type: "continue" }) },
    { label: "↷", title: "Step over", action: () => send({ type: "stepOver" }) },
    { label: "↓", title: "Step in", action: () => send({ type: "stepIn" }) },
    {
      label: "■",
      title: "Stop",
      action: () => {
        send({ type: "stop" });
        setStoppedAt(null);
      },
    },
  ];

  return (
    <section aria-label="Run and Debug" className="flex min-h-0 flex-1 flex-col bg-spanstack-navy">
      {!compact && (
        <h2 className="px-3 pb-1 pt-3 font-heading text-[11px] font-semibold uppercase tracking-widest text-spanstack-slate">
          Run and Debug
        </h2>
      )}
      <div className="flex items-center gap-1 px-3 py-1.5">
        {controls.map((c) => (
          <button
            key={c.title}
            type="button"
            title={c.title}
            aria-label={c.title}
            disabled={c.disabled}
            onClick={c.action}
            className="flex h-7 w-7 items-center justify-center rounded text-spanstack-cyan hover:bg-spanstack-panel2 disabled:cursor-not-allowed disabled:text-spanstack-slate"
          >
            {c.label}
          </button>
        ))}
        <span className="ml-2 text-[11px] text-spanstack-slate">
          debugger {status}
          {stoppedAt ? ` · stopped at ${stoppedAt}` : ""}
        </span>
      </div>
      {error && <p className="px-3 text-[13px] text-red-300">{error}</p>}
      {tasks.length > 0 && (
        <div className="px-3 pb-2">
          <h3 className="pb-1 text-[11px] font-semibold uppercase tracking-widest text-spanstack-slate">Tasks</h3>
          {tasks.map((task) => (
            <div key={task.id} className="flex items-center gap-2 py-0.5 text-[13px]">
              <span className="min-w-0 flex-1 truncate text-spanstack-cloud/90">{task.label}</span>
              {task.running && <span className="text-[11px] text-spanstack-cyan">running</span>}
              <button
                type="button"
                onClick={() => void runTask(task)}
                className="rounded bg-spanstack-panel2 px-2 py-0.5 text-xs text-spanstack-cloud hover:bg-spanstack-indigo"
              >
                Run
              </button>
            </div>
          ))}
        </div>
      )}
      <pre className="min-h-0 flex-1 overflow-y-auto whitespace-pre-wrap px-3 pb-2 font-mono text-[12px] leading-5 text-spanstack-cloud/90">
        {output || "Debug output will appear here.\n"}
      </pre>
    </section>
  );
}
