import { useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { useStore, type BottomTab } from "../state/store";
import { findings, VERDICTS } from "../lib/view";
import { verificationOf, uncovered } from "../lib/runState";
import { CaseDetail } from "./Findings";
import { useGoto } from "./useGoto";

const tone = (text: string) => (/failed|refused|could not/i.test(text) ? "bad" : /awaiting|queued|stale|incomplete/i.test(text) ? "warn" : /^status:/.test(text) ? "dim" : "ok");

/** The log and its command line. Commands only reach what the buttons already do. */
export function Terminal({ lines, onCommand }: { lines: { text: string; tone?: string }[]; onCommand: (name: string) => string | void }) {
  const [input, setInput] = useState("");
  const [typed, setTyped] = useState<{ text: string; tone?: string }[]>([]);
  const [from, setFrom] = useState(0);
  const end = useRef<HTMLDivElement>(null);
  // follow new lines while the reader is at the bottom; scrolling up stops it, scrolling back resumes
  const stick = useRef(true);
  useEffect(() => {
    const box = end.current?.closest(".bottom-body");
    if (!box) return;
    const watch = () => { stick.current = box.scrollHeight - box.scrollTop - box.clientHeight < 24; };
    box.addEventListener("scroll", watch);
    return () => box.removeEventListener("scroll", watch);
  }, []);
  useEffect(() => {
    const box = end.current?.closest(".bottom-body");
    if (box && stick.current) box.scrollTop = box.scrollHeight;
  }, [lines.length, typed.length]);
  const run = (raw: string) => {
    const name = raw.trim().replace(/^verishift\s+/, "");
    if (!name) return;
    if (name === "clear") { setFrom(lines.length); setTyped([]); return; }
    const reply = onCommand(name);
    setTyped((t) => [...t, { text: `> ${raw}`, tone: "cmd" }, ...(reply ? [{ text: reply, tone: "dim" }] : [])]);
  };
  return (
    <div role="log" aria-label="Activity">
      {[...lines.slice(from), ...typed].map((l, i) => <div key={i} className={`log ${l.tone ?? ""}`}>{l.text}</div>)}
      <form className="prompt" onSubmit={(e) => { e.preventDefault(); run(input); setInput(""); }}>
        <span>&gt;</span><input value={input} onChange={(e) => setInput(e.target.value)} aria-label="Terminal command" placeholder="help" spellCheck={false} />
      </form>
      <div ref={end} />
    </div>
  );
}

export function BottomPanel() {
  const s = useStore();
  const goto = useGoto();
  const f = findings(s.run);
  const v = verificationOf(s.run!);
  const problems = f.failed.length + f.survivors.length;
  const chosen = v?.cases.find((c) => c.test_case_id === s.selectedCase) ?? f.failed[0] ?? v?.cases[0];
  const missing = uncovered(s.run!, v);
  const tab = (id: BottomTab, label: string, n?: number) => (
    <button role="tab" aria-selected={s.bottom === id} onClick={() => s.set({ bottom: id })}>{label}{!!n && <i>{n}</i>}</button>
  );
  return (
    <div className="bottom">
      <div className="bottom-tabs" role="tablist">
        {tab("activity", "Terminal")}{tab("problems", "Problems", problems)}{tab("tests", "Tests")}{tab("output", "Output")}
        <button className="icon-btn" style={{ marginLeft: "auto" }} aria-label="Close panel" onClick={() => s.set({ bottomOpen: false })}><X size={13} /></button>
      </div>
      <div className="bottom-body">
        {s.bottom === "activity" && <Terminal lines={s.activity.map((a) => ({ text: `${a.at}  ${a.text}`, tone: tone(a.text) }))} onCommand={(name) => {
          if (name === "help") return "verify  status  clear";
          if (name === "status") return `run ${s.run!.id}: ${s.run!.status}, candidate ${s.view?.candidate_sha256?.slice(0, 8) ?? "none"}`;
          if (name === "verify") {
            if (s.busy || s.running || s.unsaved || !s.run!.test_cases?.length || !s.view?.candidate_sha256) return "Verification cannot start now.";
            void s.actions.reverify();
            return;
          }
          return "Unknown command. This is not a shell. Type help.";
        }} />}
        {s.bottom === "problems" && <>
          {!problems && <p className="note">{v ? "No problems in the recorded evidence." : "Nothing recorded yet."}</p>}
          {f.failed.map((c) => <button key={c.test_case_id} className="problem bad" onClick={() => s.set({ selectedCase: c.test_case_id, bottom: "output" })}><b>error</b>{c.test_case_id}: {VERDICTS[c.verdict].label}</button>)}
          {f.survivors.map((m) => <button key={m.id} className="problem warn" onClick={() => goto.python(m.line)}><b>test gap</b>{m.id} survived: {m.description}<small>line {m.line}</small></button>)}
        </>}
        {s.bottom === "tests" && (v ? <>
          {missing.length > 0 && <p className="note tone-warn">Not in these results: {missing.join(", ")}</p>}
          <table className={`grid${s.view?.stale ? " is-stale" : ""}`}>
            <thead><tr><th>Case</th><th>Origin</th><th>Input</th><th>COBOL</th><th>Python</th><th>Result</th></tr></thead>
            <tbody>{v.cases.map((c) => <tr key={c.test_case_id}>
              <td><button className="link" onClick={() => s.set({ selectedCase: c.test_case_id, bottom: "output" })}>{c.test_case_id}</button></td><td>{c.origin}</td>
              <td><code>{s.run!.test_cases?.find((t) => t.id === c.test_case_id)?.stdin}</code></td><td><code>{c.cobol.stdout}</code></td><td><code>{c.python.stdout}</code></td>
              <td className={`tone-${VERDICTS[c.verdict].tone}`}>{VERDICTS[c.verdict].label}</td>
            </tr>)}</tbody>
          </table>
        </> : <p className="note">No test results recorded.</p>)}
        {s.bottom === "output" && (chosen ? <><p><b>{chosen.test_case_id}</b> <span className={`tone-${VERDICTS[chosen.verdict].tone}`}>{VERDICTS[chosen.verdict].label}</span></p><CaseDetail item={chosen} /></> : <p className="note">No output recorded.</p>)}
      </div>
    </div>
  );
}
