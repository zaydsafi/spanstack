import type { SidebarView } from "../lib/types";
import logoUrl from "../assets/spanstack-logo.svg";

interface Props {
  view: SidebarView;
  onChange(view: SidebarView): void;
  onCommandPalette(): void;
  gitChangeCount: number;
}

const ITEMS: { id: SidebarView; label: string; glyph: string }[] = [
  { id: "explorer", label: "Explorer", glyph: "▦" },
  { id: "git", label: "Source Control", glyph: "⑂" },
  { id: "debug", label: "Run and Debug", glyph: "▷" },
];

export default function ActivityBar({ view, onChange, onCommandPalette, gitChangeCount }: Props) {
  return (
    <nav
      aria-label="Activity bar"
      className="flex w-12 shrink-0 flex-col items-center gap-1 border-r border-spanstack-border bg-spanstack-panel py-2"
    >
      <img src={logoUrl} alt="Spanstack" className="mb-2 h-8 w-8 rounded-lg" title="Spanstack Studio" />
      {ITEMS.map((item) => (
        <button
          key={item.id}
          type="button"
          title={item.label}
          aria-label={item.label}
          aria-pressed={view === item.id}
          onClick={() => onChange(item.id)}
          className={`relative flex h-10 w-10 items-center justify-center rounded-lg text-lg transition-colors ${
            view === item.id
              ? "bg-spanstack-indigo/25 text-spanstack-cyan"
              : "text-spanstack-slate hover:bg-spanstack-panel2 hover:text-spanstack-cloud"
          }`}
        >
          <span aria-hidden>{item.glyph}</span>
          {item.id === "git" && gitChangeCount > 0 && (
            <span className="absolute right-0.5 top-0.5 min-w-4 rounded-full bg-spanstack-violet px-1 text-center text-[10px] font-semibold leading-4 text-white">
              {gitChangeCount}
            </span>
          )}
        </button>
      ))}
      <div className="mt-auto">
        <button
          type="button"
          title="Command Palette (Ctrl/Cmd+K)"
          aria-label="Command Palette"
          onClick={onCommandPalette}
          className="flex h-10 w-10 items-center justify-center rounded-lg text-lg text-spanstack-slate transition-colors hover:bg-spanstack-panel2 hover:text-spanstack-cloud"
        >
          <span aria-hidden>⌘</span>
        </button>
      </div>
    </nav>
  );
}
