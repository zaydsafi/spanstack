import type { Diagnostic } from "../lib/types";

interface Props {
  branch: string | null;
  gitChangeCount: number;
  diagnostics: Diagnostic[];
  activePath: string | null;
  language: string | null;
  cursor: { line: number; column: number };
  dirty: boolean;
  backend: string;
  onProblemsClick(): void;
}

export default function StatusBar({
  branch,
  gitChangeCount,
  diagnostics,
  activePath,
  language,
  cursor,
  dirty,
  backend,
  onProblemsClick,
}: Props) {
  const errors = diagnostics.filter((d) => d.severity === "error").length;
  const warnings = diagnostics.filter((d) => d.severity === "warning").length;
  return (
    <footer className="flex h-6 shrink-0 items-center gap-4 bg-gradient-to-r from-spanstack-indigo to-spanstack-violet px-3 text-[12px] text-white">
      <span title="Git branch">
        <span aria-hidden>⑂ </span>
        {branch ?? "no repo"}
        {gitChangeCount > 0 ? ` · ${gitChangeCount} changed` : ""}
      </span>
      <button type="button" onClick={onProblemsClick} title="Show problems" className="rounded px-1 hover:bg-white/15">
        ✕ {errors} ⚠ {warnings}
      </button>
      <span className="min-w-0 truncate text-white/85">{activePath ?? "Spanstack Studio"}</span>
      <span className="ml-auto flex shrink-0 items-center gap-4">
        {dirty && <span title="Unsaved changes">● unsaved</span>}
        <span>
          Ln {cursor.line}, Col {cursor.column}
        </span>
        {language && <span className="capitalize">{language}</span>}
        <span title="Studio backend">{backend}</span>
      </span>
    </footer>
  );
}

