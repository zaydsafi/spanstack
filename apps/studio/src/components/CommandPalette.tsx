import { useEffect, useMemo, useRef, useState } from "react";

export interface PaletteCommand {
  id: string;
  label: string;
  hint?: string;
  run(): void;
}

interface Props {
  open: boolean;
  commands: PaletteCommand[];
  onClose(): void;
}

export default function CommandPalette({ open, commands, onClose }: Props) {
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (open) {
      setQuery("");
      setSelected(0);
      inputRef.current?.focus();
    }
  }, [open ]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return q ? commands.filter((c) => c.label.toLowerCase().includes(q)) : commands;
  }, [commands, query]);

  if (!open) return null;

  const choose = (command: PaletteCommand | undefined) => {
    if (!command) return;
    onClose();
    command.run();
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Command Palette"
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/50 pt-24"
      onClick={onClose}
    >
      <div
        className="w-full max-w-xl overflow-hidden rounded-xl border border-spanstack-border bg-spanstack-panel shadow-2xl shadow-black/60"
        onClick={(e) => e.stopPropagation()}
      >
        <input
          ref={inputRef}
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setSelected(0);
          }}
          onKeyDown={(e) => {
            if (e.key === "Escape") onClose();
            if (e.key === "ArrowDown") {
              e.preventDefault();
              setSelected((s) => Math.min(s + 1, filtered.length - 1));
            }
            if (e.key === "ArrowUp") {
              e.preventDefault();
              setSelected((s) => Math.max(s - 1, 0));
            }
            if (e.key === "Enter") choose(filtered[selected]);
          }}
          placeholder="Type a command…"
          aria-label="Command"
          className="w-full border-b border-spanstack-border bg-transparent px-4 py-3 text-sm text-spanstack-cloud outline-none placeholder:text-spanstack-slate"
        />
        <ul className="max-h-80 overflow-y-auto py-1">
          {filtered.length === 0 && (
            <li className="px-4 py-2 text-sm text-spanstack-slate">No matching commands.</li>
          )}
          {filtered.map((command, i) => (
            <li key={command.id}>
              <button
                type="button"
                onMouseEnter={() => setSelected(i)}
                onClick={() => choose(command)}
                className={`flex w-full items-center justify-between px-4 py-2 text-left text-sm ${
                  i === selected ? "bg-spanstack-indigo text-white" : "text-spanstack-cloud/90"
                }`}
              >
                <span>{command.label}</span>
                {command.hint && (
                  <span className={i === selected ? "text-white/70" : "text-spanstack-slate"}>
                    {command.hint}
                  </span>
                )}
              </button>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
