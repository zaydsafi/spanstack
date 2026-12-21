import type { Diagnostic } from "../lib/types";

interface Props {
  diagnostics: Diagnostic[];
  onOpen(path: string): void;
}

const SEVERITY_GLYPH: Record<Diagnostic["severity"], { glyph: string; cls: string }> = {
  error: { glyph: "✕", cls: "text-red-400" },
  warning: { glyph: "⚠", cls: "text-amber-300" },
  info: { glyph: "ℹ", cls: "text-spanstack-cyan" },
  hint: { glyph: "•", cls: "text-spanstack-slate" },
};

export default function ProblemsPanel({ diagnostics, onOpen }: Props) {
  if (diagnostics.length === 0) {
    return (
      <div className="flex min-h-0 flex-1 items-center justify-center bg-spanstack-navy text-sm text-spanstack-slate">
        No problems detected in open files.
      </div>
    );
  }
  return (
    <div className="min-h-0 flex-1 overflow-y-auto bg-spanstack-navy px-2 py-1 text-[13px]">
      {diagnostics.map((d, i) => {
        const { glyph, cls } = SEVERITY_GLYPH[d.severity];
        return (
          <button
            key={`${d.path}-${d.line}-${d.column}-${i}`}
            type="button"
            onClick={() => onOpen(d.path)}
            className="flex w-full items-baseline gap-2 rounded px-2 py-1 text-left hover:bg-spanstack-panel2"
          >
            <span aria-hidden className={cls}>{glyph}</span>
            <span className="text-spanstack-cloud/90">{d.message}</span>
            {d.code && <span className="text-xs text-spanstack-slate">({d.code})</span>}
            <span className="ml-auto shrink-0 font-mono text-xs text-spanstack-slate">
              {d.path}:{d.line}:{d.column}
            </span>
          </button>
        );
      })}
    </div>
  );
}
