import type { OpenTab } from "../lib/types";

interface Props {
  tabs: OpenTab[];
  activePath: string | null;
  onSelect(path: string): void;
  onClose(path: string): void;
}

export default function EditorTabs({ tabs, activePath, onSelect, onClose }: Props) {
  if (tabs.length === 0) return null;
  return (
    <div role="tablist" aria-label="Open editors" className="flex shrink-0 overflow-x-auto border-b border-spanstack-border bg-spanstack-panel">
      {tabs.map((tab) => {
        const name = tab.path.split("/").pop() ?? tab.path;
        const active = tab.path === activePath;
        return (
          <div
            key={tab.path}
            role="tab"
            aria-selected={active}
            title={tab.path}
            className={`group flex shrink-0 items-center gap-2 border-r border-spanstack-border px-3 py-2 text-[13px] ${
              active
                ? "bg-spanstack-navy text-spanstack-cloud shadow-[inset_0_2px_0_#06B6D4]"
                : "text-spanstack-slate hover:bg-spanstack-panel2 hover:text-spanstack-cloud"
            }`}
          >
            <button type="button" onClick={() => onSelect(tab.path)} className="flex items-center gap-2">
              <span aria-hidden className={tab.language === "spanstack" ? "text-spanstack-cyan" : "text-spanstack-slate"}>◆</span>
              <span>{name}</span>
              {tab.dirty && <span aria-label="unsaved changes" className="h-2 w-2 rounded-full bg-spanstack-cyan" />}
            </button>
            <button
              type="button"
              aria-label={`Close ${name}`}
              onClick={() => onClose(tab.path)}
              className="rounded px-0.5 text-spanstack-slate opacity-0 transition-opacity hover:text-spanstack-cloud group-hover:opacity-100"
            >
              ×
            </button>
          </div>
        );
      })}
    </div>
  );
}
