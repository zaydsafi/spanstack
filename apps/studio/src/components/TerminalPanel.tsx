import { useEffect, useRef, useState } from "react";
import { connectStudioSocket, stripAnsi, type StudioSocket, type WsStatus } from "../lib/ws";

/**
 * Integrated terminal over /ws/terminal.
 * Protocol: client sends {type:"input", data} / {type:"resize", cols, rows};
 * server sends {type:"output", data} (plain-text frames also accepted).
 * Foundation rendering is line-based plain text (ANSI stripped) — a full
 * VT emulator (xterm.js) is a later milestone, not a silent gap.
 */
export default function TerminalPanel({ active }: { active: boolean }) {
  const [output, setOutput] = useState("");
  const [input, setInput] = useState("");
  const [status, setStatus] = useState<WsStatus>("connecting");
  const socketRef = useRef<StudioSocket | null>(null);
  const scrollRef = useRef<HTMLPreElement>(null);
  const startedRef = useRef(false);

  useEffect(() => {
    if (!active || startedRef.current) return;
    startedRef.current = true;
    const socket = connectStudioSocket("/ws/terminal", {
      onStatus: setStatus,
      onMessage: (message) => {
        if (message.type === "output" && typeof message.data === "string") {
          setOutput((prev) => (prev + stripAnsi(message.data as string)).slice(-200_000));
        }
      },
    });
    socketRef.current = socket;
    return () => {
      socket.close();
      socketRef.current = null;
      startedRef.current = false;
    };
  }, [active]);

  useEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [output]);

  const submit = () => {
    const line = input;
    setInput("");
    setOutput((prev) => prev + line + "\n");
    socketRef.current?.send({ type: "input", data: line + "\n" });
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col bg-spanstack-navy">
      <div className="flex items-center justify-between px-3 py-1 text-[11px] text-spanstack-slate">
        <span>
          Terminal ·{" "}
          <span className={status === "open" ? "text-spanstack-cyan" : "text-amber-300"}>
            {status === "open" ? "connected" : status}
          </span>
        </span>
        <button type="button" onClick={() => setOutput("")} className="rounded px-1.5 hover:bg-spanstack-panel2 hover:text-spanstack-cloud">
          Clear
        </button>
      </div>
      <pre
        ref={scrollRef}
        className="min-h-0 flex-1 overflow-y-auto whitespace-pre-wrap px-3 font-mono text-[12.5px] leading-5 text-spanstack-cloud/90"
      >
        {output || "Connecting to the workspace shell…\n"}
      </pre>
      <div className="flex items-center gap-2 border-t border-spanstack-border px-3 py-1.5">
        <span aria-hidden className="font-mono text-spanstack-cyan">❯</span>
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") submit();
            if (e.key === "c" && e.ctrlKey) {
              socketRef.current?.send({ type: "input", data: "\u0003" });
              setInput("");
            }
          }}
          placeholder="Type a command and press Enter"
          aria-label="Terminal input"
          className="min-w-0 flex-1 bg-transparent font-mono text-[12.5px] text-spanstack-cloud outline-none placeholder:text-spanstack-slate"
        />
      </div>
    </div>
  );
}
