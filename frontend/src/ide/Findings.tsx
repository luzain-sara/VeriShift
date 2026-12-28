import type { CaseComparison } from "../api/types";
import { useStore } from "../state/store";
import { findings, missingFiles, rulesOf, VERDICTS } from "../lib/view";
import { useGoto } from "./useGoto";
import { RuleEvidence } from "./RuleEvidence";

export function CaseDetail({ item }: { item: CaseComparison }) {
  const s = useStore();
  const missing = missingFiles(s.run!, item);
  return (
    <div>
      {missing.length > 0 && <p className="note tone-bad">Missing output files: {missing.join(", ")}</p>}
      {item.verdict === "unavailable" && <p className="note tone-warn">The stored output cannot prove these matched. Treat it as unconfirmed and run verification again.</p>}
      {item.diffs.map((d, i) => <pre key={i} className="output">{`${d.channel}${d.line ? ` line ${d.line}` : ""}\nCOBOL : ${d.expected}\nPython: ${d.actual}`}</pre>)}
      {(["cobol", "python"] as const).map((side) => {
        const r = item[side];
        const files = Object.entries(r.output_files);
        return (
          <details key={side} open={r.status !== "ok"}>
            <summary>{side === "cobol" ? "COBOL" : "Python"}: {r.status}, exit {r.exit_code ?? "none"}, {r.duration_ms} ms, {r.execution_mode === "docker" ? "Docker" : "mock"}</summary>
            {r.stdout && <pre className="output" aria-label={`${side} stdout`}>{r.stdout}</pre>}
            {r.stderr && <pre className="output tone-bad" aria-label={`${side} stderr`}>{r.stderr}</pre>}
            {files.map(([path, text]) => <div key={path}><small>{path}</small><pre className="output">{text}</pre></div>)}
            {r.truncated && <p className="note tone-warn">Output was truncated.</p>}
            <p className="mono">{r.runtime_version ?? "runtime version not recorded"} · {r.image_id ?? "image ID not recorded"}{r.attempts && r.attempts > 1 ? ` · ${r.attempts} attempts` : ""}</p>
          </details>
        );
      })}
    </div>
  );
}

export function Findings() {
  const s = useStore();
  const goto = useGoto();
  const f = findings(s.run);
  const rules = rulesOf(s.run);
  return (
    <div className={s.view?.stale ? "is-stale" : ""}>
      <h3>Behavior differences and errors</h3>
      {f.notExecuted > 0 && <p className="note tone-warn">{f.notExecuted} test case{f.notExecuted === 1 ? " was" : "s were"} not executed, so nothing was compared for {f.notExecuted === 1 ? "it" : "them"}.</p>}
      {!f.failed.length && !f.notExecuted && <p className="note">{s.run?.verification ? "No differences in the recorded cases. This does not prove equivalence." : "Nothing has been verified yet."}</p>}
      {f.failed.map((c) => (
        <button key={c.test_case_id} className="finding bad" onClick={() => s.set({ selectedCase: c.test_case_id, bottom: "output", bottomOpen: true })}>
          <b>{c.test_case_id}: {VERDICTS[c.verdict].label}</b>
          <small>{c.diffs[0] ? `${c.diffs[0].channel}${c.diffs[0].line ? ` line ${c.diffs[0].line}` : ""}` : "See output"}</small>
        </button>
      ))}
      <h3>Verification gaps</h3>
      {!f.survivors.length && <p className="note">{s.run?.mutation ? "No surviving mutant among those evaluated." : "Mutation testing has not run."}</p>}
      {f.survivors.map((m) => (
        <button key={m.id} className="finding warn" onClick={() => goto.python(m.line)}>
          <b>{m.id} survived: {m.description}</b>
          <small>{m.rule_ids.join(", ") || "no linked rule"}, line {m.line}. The tests did not notice this change.</small>
        </button>
      ))}
      <details>
        <summary>Translator rules and rule evidence</summary>
      {rules.map((r) => (
        <button key={r.id} className="finding" aria-pressed={s.rule === r.id} onClick={() => goto.rule(r.id)}>
          <b>{r.id}</b>
          <small>{r.description} {r.cobol.length ? `· COBOL ${r.cobol.length} lines` : ""}{r.python.length ? "" : " · no Python mapping"}</small>
        </button>
      ))}
      <RuleEvidence />
      </details>
      {(f.unsupported.length > 0 || f.limitations.length > 0) && <>
        <h3>Unsupported and limitations</h3>
        <ul className="plain">
          {f.unsupported.map((u, i) => <li key={`u${i}`} className="tone-warn">{u.construct}{u.line ? ` (line ${u.line})` : ""}: {u.note}</li>)}
          {f.limitations.map((l, i) => <li key={i}>{l}</li>)}
        </ul>
      </>}
    </div>
  );
}
