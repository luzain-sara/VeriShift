/* The staged journey on the Code screen: what was read, what was found, and the run of each step. */
import { useEffect, useRef, useState } from "react";
import { Check, RefreshCw } from "lucide-react";
import AICodeRun from "../components/kokonutui/ai-code-run";
import type { StageRule } from "../lib/analysis";

export function Progress({ value, label, busy }: { value: number; label: string; busy?: boolean }) {
  return (
    <div className="wf-progress" role="progressbar" aria-label={label} aria-valuenow={Math.round(value * 100)} aria-valuemin={0} aria-valuemax={100} data-done={value >= 1} data-busy={!!busy}>
      <i style={{ transform: `scaleX(${value})` }} />
      <span key={label} className="wf-rise">{label}</span>
    </div>
  );
}

export function RuleChips({ rules, selected, onSelect }: { rules: StageRule[]; selected: string | null; onSelect: (r: StageRule) => void }) {
  if (!rules.length) return null;
  return (
    <div className="wf-chips wf-rise" aria-label="Business rules">
      {rules.map((r) => <button key={r.id} aria-pressed={selected === r.id} title={r.title} onClick={() => onSelect(r)}>{r.label} {r.title}</button>)}
    </div>
  );
}

/** Stands in for the editor while the backend is reading or translating. It moves only while the request is open. */
export function AnalysisRun({ code, filename, message, stdout }: { code: string; filename: string; message: string; stdout?: string }) {
  const lines = code.trimEnd();
  const total = lines.split("\n").length;
  const [tick, setTick] = useState(0);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // the prototype's reading pace; it starts over for as long as the request is still open
    const t = window.setInterval(() => setTick((n) => n + 1), Math.min(320, Math.max(60, 4800 / total)));
    return () => clearInterval(t);
  }, [total]);
  const line = (tick % total) + 1;
  useEffect(() => { if (box.current) box.current.scrollTop = line * 20 - box.current.clientHeight / 2; }, [line]);
  return (
    <div className="wf-run" ref={box}>
      <AICodeRun className="max-w-none" badge="cbl" status="running" activeLine={line} code={lines} filename={filename} message={message}
        stdout={stdout ?? `${Math.floor((tick * Math.min(320, Math.max(60, 4800 / total))) / 1000)} s elapsed`} />
    </div>
  );
}

const lineCount = (r: StageRule) => {
  const n = r.refs.reduce((sum, x) => sum + x.end_line - x.start_line + 1, 0);
  return n ? `${n} line${n === 1 ? "" : "s"}` : "";
};

export function RuleList({ rules, onSelect, selected }: { rules: StageRule[]; selected: string | null; onSelect: (r: StageRule) => void }) {
  // rules join the list one at a time, as in the design; they are all already extracted
  const [shown, setShown] = useState(1);
  useEffect(() => {
    if (!rules.length) return setShown(1); // read again: reveal them again
    if (shown >= rules.length) return;
    const t = window.setTimeout(() => setShown((n) => n + 1), 140);
    return () => clearTimeout(t);
  }, [shown, rules.length]);
  return (
    <ul>
      {rules.slice(0, shown).map((r) => (
        <li key={r.id} className="wf-rise">
          <button aria-pressed={selected === r.id} onClick={() => onSelect(r)} title={[r.title, ...r.refs.map((x) => `${x.path}:${x.start_line}-${x.end_line}`)].join("\n")}>
            <b>{r.label}</b><span>{r.title}</span>
            <small>{lineCount(r)}</small>
          </button>
        </li>
      ))}
    </ul>
  );
}

export function Ingested({ files, lines, what = "Ingested" }: { files: number; lines: number; what?: string }) {
  return (
    <section>
      <h3>Step 1: Repository ingestion</h3>
      <p className="wf-ok"><Check size={13} />{what} · {files} files · {lines} lines</p>
    </section>
  );
}

export function Extraction({ rules, reading, error, notes, parsed = true, selected, onSelect, onAgain, active }: {
  rules: StageRule[]; reading: boolean; error?: string; notes: string[]; parsed?: boolean; selected: string | null; onSelect: (r: StageRule) => void; onAgain: () => void; active?: boolean;
}) {
  return (
    <section data-active={active || undefined}>
      <h3>Step 2: Rule extraction &amp; understanding</h3>
      {reading && <><p role="status">Extracting rules...</p><div className="wf-bar" data-busy="true"><i style={{ transform: "scaleX(0.6)" }} /></div></>}
      {error && <p className="note tone-bad" role="alert">Extraction failed: {error}</p>}
      <RuleList rules={rules} selected={selected} onSelect={onSelect} />
      {!reading && !error && <p className="note">{rules.length} rule{rules.length === 1 ? "" : "s"} {parsed ? "found by deterministic parsing. They restate the source" : "written by the translator. They describe the source"} and are not proven.</p>}
      {notes.map((n) => <p key={n} className="note">{n}</p>)}
      {!reading && parsed && <button className="as-btn wf-wide" onClick={onAgain}><RefreshCw size={12} />Re-run Extraction</button>}
    </section>
  );
}

/** Brings the step marked active to the top of the panel, each time the step changes and only then. */
export function useFollowStep(step: string) {
  const pane = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const box = pane.current, to = box?.querySelector("[data-active]");
    if (box && to) box.scrollTo?.({ top: box.scrollTop + to.getBoundingClientRect().top - box.getBoundingClientRect().top - 12, behavior: "smooth" });
  }, [step]);
  return pane;
}
