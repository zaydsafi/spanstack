import { useState } from "react";
import type { FileNode } from "../lib/types";

interface Props {
  rootName: string;
  tree: FileNode[];
  activePath: string | null;
  loading: boolean;
  error: string | null;
  onOpenFile(path: string): void;
  onRefresh(): void;
  onCreate(path: string, kind: "file" | "directory"): void;
}

export default function Explorer({
  rootName,
  tree,
  activePath,
  loading,
  error,
  onOpenFile,
  onRefresh,
  onCreate,
}: Props) {
  const create = (kind: "file" | "directory") => {
    const path = window.prompt(
      kind === "file" ? "New file (workspace-relative path):" : "New folder (workspace-relative path):",
    );
    if (path?.trim()) onCreate(path.trim(), kind);
  };

  return (
    <section aria-label="Explorer" className="flex min-h-0 flex-1 flex-col">
      <header className="flex items-center justify-between px-3 pb-1 pt-3">
        <h2 className="font-heading text-[11px] font-semibold uppercase tracking-widest text-spanstack-slate">
          Explorer
        </h2>
        <div className="flex gap-1 text-spanstack-slate">
          <button type="button" title="New file" onClick={() => create("file")} className="rounded px-1.5 hover:bg-spanstack-panel2 hover:text-spanstack-cloud">＋</button>
          <button type="button" title="New folder" onClick={() => create("directory")} className="rounded px-1.5 hover:bg-spanstack-panel2 hover:text-spanstack-cloud">▦＋</button>
          <button type="button" title="Refresh" onClick={onRefresh} className="rounded px-1.5 hover:bg-spanstack-panel2 hover:text-spanstack-cloud">↻</button>
        </div>
      </header>
      <div className="px-3 pb-1 font-heading text-xs font-semibold text-spanstack-cloud">
        {rootName || "Workspace"}
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-1 pb-3 text-[13px]">
        {loading && <p className="px-2 py-1 text-spanstack-slate">Loading…</p>}
        {error && <p className="px-2 py-1 text-red-300">{error}</p>}
        {!loading && !error && tree.length === 0 && (
          <p className="px-2 py-1 text-spanstack-slate">Empty workspace.</p>
        )}
        {tree.map((node) => (
          <TreeNode key={node.path} node={node} depth={0} activePath={activePath} onOpenFile={onOpenFile} />
        ))}
      </div>
    </section>
  );
}

function TreeNode({
  node,
  depth,
  activePath,
  onOpenFile,
}: {
  node: FileNode;
  depth: number;
  activePath: string | null;
  onOpenFile(path: string): void;
}) {
  const [expanded, setExpanded] = useState(depth < 1);
  const indent = { paddingLeft: `${depth * 14 + 6}px` };

  if (node.kind === "directory") {
    return (
      <div>
        <button
          type="button"
          style={indent}
          onClick={() => setExpanded((v) => !v)}
          className="flex w-full items-center gap-1 rounded py-0.5 pr-2 text-left text-spanstack-cloud/90 hover:bg-spanstack-panel2"
        >
          <span aria-hidden className="w-3 text-[10px] text-spanstack-slate">{expanded ? "▾" : "▸"}</span>
          <span aria-hidden className="text-spanstack-violet">▦</span>
          <span className="truncate">{node.name}</span>
        </button>
        {expanded &&
          (node.children ?? []).map((child) => (
            <TreeNode key={child.path} node={child} depth={depth + 1} activePath={activePath} onOpenFile={onOpenFile} />
          ))}
      </div>
    );
  }

  const isSpanstack = /\.(spanstack|nx)$/.test(node.name);
  return (
    <button
      type="button"
      style={indent}
      onClick={() => onOpenFile(node.path)}
      className={`flex w-full items-center gap-1 rounded py-0.5 pr-2 text-left hover:bg-spanstack-panel2 ${
        activePath === node.path ? "bg-spanstack-indigo/25 text-spanstack-cloud" : "text-spanstack-cloud/80"
      }`}
    >
      <span aria-hidden className="w-3" />
      <span aria-hidden className={isSpanstack ? "text-spanstack-cyan" : "text-spanstack-slate"}>
        {isSpanstack ? "◆" : "▤"}
      </span>
      <span className="truncate">{node.name}</span>
    </button>
  );
}
