import { useRef, type KeyboardEvent, type ReactNode } from "react";

export interface TabDef { id: string; label: string; count?: number; icon?: ReactNode }

/** Accessible tab list: roving tabindex, arrow/Home/End keys, panel linked by aria-controls. */
export function Tabs({ tabs, active, onChange, label, solid = false, idPrefix = "tab" }: {
  tabs: TabDef[]; active: string; onChange: (id: string) => void; label: string; solid?: boolean; idPrefix?: string;
}) {
  const refs = useRef<Record<string, HTMLButtonElement | null>>({});
  function onKey(e: KeyboardEvent) {
    const i = tabs.findIndex((t) => t.id === active);
    const to = e.key === "ArrowRight" ? (i + 1) % tabs.length : e.key === "ArrowLeft" ? (i - 1 + tabs.length) % tabs.length
      : e.key === "Home" ? 0 : e.key === "End" ? tabs.length - 1 : -1;
    if (to < 0) return;
    e.preventDefault(); onChange(tabs[to].id); refs.current[tabs[to].id]?.focus();
  }
  return (
    <div className="tabs" role="tablist" aria-label={label} onKeyDown={onKey}>
      {tabs.map((t) => (
        <button key={t.id} ref={(el) => { refs.current[t.id] = el; }} role="tab" id={`${idPrefix}-${t.id}`} type="button"
                aria-selected={active === t.id} aria-controls={`${idPrefix}-panel`} tabIndex={active === t.id ? 0 : -1}
                className={`tab${solid ? " solid" : ""}`} onClick={() => onChange(t.id)}>
          {t.icon}{t.label}{t.count !== undefined && <span className="count">{t.count}</span>}
        </button>
      ))}
    </div>
  );
}

export function TabPanel({ active, idPrefix = "tab", scroll = false, children }: { active: string; idPrefix?: string; scroll?: boolean; children: ReactNode }) {
  return <div className={`tabpanel${scroll ? " scroll" : ""}`} role="tabpanel" id={`${idPrefix}-panel`} aria-labelledby={`${idPrefix}-${active}`} tabIndex={0}>{children}</div>;
}
