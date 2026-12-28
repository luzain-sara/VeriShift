/* Semantic mutation testing and test generation, as two separate cards. Everything shown is from the stored report
   or the proposals endpoint. */
import { useState } from "react";
import { Play } from "lucide-react";
import type { Mutant, TestCase, TestProposal } from "../api/types";
import AITestResults from "../components/kokonutui/ai-test-results";
import type { TestSuite } from "../components/kokonutui/ai-test-results";
import { AddCase } from "../ide/SidePanel";
import { useGoto } from "../ide/useGoto";
import { moduleLine, modulesOf } from "../lib/bundle";
import { gapRows, mutationOf, percent } from "../lib/evidence";
import { counted, stageOf } from "../lib/live";
import { isActive, stageLabel, verificationOf } from "../lib/runState";
import { rulesOf } from "../lib/view";
import { useStore } from "../state/store";

const UNLINKED = "No linked rule";
const NEUTRAL: Partial<Record<Mutant["status"], string>> = { timeout: "timeout", invalid: "invalid", suspected_equivalent: "suspected equivalent" };
/** The two sides of the report's own "old -> new" description; null when it is not written that way. */
const planted = (description: string) => /^(.+?) -> (.+)$/.exec(description);

export function MutationCards() {
  const s = useStore();
  const goto = useGoto();
  const run = s.run!;
  const m = mutationOf(run), c = m?.completeness;
  // mutation testing is one stage of verification, so the card waits for the whole run rather than show the old score
  const running = isActive(run);
  const idle = !s.busy && !running && !s.unsaved && !s.offline;
  const canVerify = idle && !!run.python_source && !!run.test_cases?.length;
  const reverify = () => void s.actions.reverify();

  const [skipped, setSkipped] = useState<string[]>([]);
  const [tab, setTab] = useState<"suggested" | "own">("suggested");
  const survivors = (m?.mutants ?? []).filter((x) => x.status === "survived");
  const selected = survivors.filter((x) => !skipped.includes(x.id)).map((x) => x.id);

  /* One AI-26 suite per business rule. A mutant is counted once, under its first rule. */
  const reasons = new Map(gapRows(run).map((g) => [g.mutant.id, g.reason]));
  // a missing rule link is not why a change went unnoticed; the grouping already says it
  const why = (id: string) => { const r = reasons.get(id); return r && !r.includes("business-rule association unavailable") ? r : null; };
  const titles = new Map(rulesOf(run).map((r) => [r.id, r.description]));
  const modules = modulesOf(run.python_source ?? "");
  const groups = new Map<string, TestSuite["tests"]>();
  for (const x of m?.mutants ?? []) {
    const gap = x.status === "survived", parts = planted(x.description), key = x.rule_ids[0] ?? UNLINKED;
    const note = x.status === "killed" ? (x.killed_by[0] ? `caught by ${x.killed_by[0]}` : "caught") : NEUTRAL[x.status];
    const line = moduleLine(modules, x.line);
    groups.set(key, [...(groups.get(key) ?? []), {
      name: note ? `${x.description}  ·  ${note}` : x.description,
      status: x.status === "killed" ? "pass" : gap ? "fail" : "skip",
      error: gap ? { message: why(x.id) ?? "No test noticed this change.", expected: parts?.[1], received: parts?.[2] } : undefined,
      extra: gap ? (
        <div className="mt-row">
          <label><input type="checkbox" aria-label={`Select ${x.id} ${x.description}`} checked={!skipped.includes(x.id)}
            onChange={(e) => setSkipped((p) => (e.target.checked ? p.filter((id) => id !== x.id) : [...p, x.id]))} />Generate a test for this</label>
          <button className="mt-link" onClick={() => goto.python(x.line, "/assurance")}>Open line {line.line}</button>
        </div>
      ) : undefined,
    }]);
  }
  const suites: TestSuite[] = [...groups].map(([id, tests]) => ({ id, name: [id, titles.get(id)].filter(Boolean).join(" "), tests }));

  const offered = s.proposals?.list ?? [];
  const linked = offered.filter((p) => p.target_mutant_ids.some((id) => selected.includes(id)));
  const unlinked = offered.filter((p) => !p.target_mutant_ids.length);
  const box = (p: TestProposal, i: number) => {
    const test = p.test_case;
    const id = test.id ?? `G${(run.test_cases?.length ?? 0) + 1}`;
    const added = !!run.test_cases?.some((t) => t.id === test.id);
    const rules = test.rule_ids?.join(", ");
    const targets = p.target_mutant_ids.map((t) => `${t}: ${m?.mutants.find((x) => x.id === t)?.description ?? "not in this report"}`);
    return (
      <article key={test.id ?? i} className="mt-case">
        <header><b title={test.id}>{test.id ?? "No ID"}</b><span className="as-chip">{rules || UNLINKED}</span></header>
        <h3>{p.rationale.join(" ")}</h3>
        <h4>Input</h4>
        <pre>{test.stdin?.trimEnd() || "(no standard input)"}</pre>
        {Object.entries(test.files ?? {}).map(([name, text]) => <div key={name}><h4>File {name}</h4><pre>{String(text)}</pre></div>)}
        {p.expected && p.expected_source === "reviewed_contract" && <>
          <h4>Expected (reviewed contract)</h4>
          <dl>{Object.entries(p.expected).map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
        </>}
        <footer>
          {targets.length > 0 && <p>Targets <code>{targets.join("; ")}</code></p>}
          <button className="as-btn" disabled={!idle || added} onClick={() => void s.actions.addCase({ origin: "generated", ...test, id } as TestCase)}>{added ? "In the suite" : "Add and verify"}</button>
        </footer>
      </article>
    );
  };

  return (
    <>
      <section className="mt-card" aria-label="Semantic mutation testing">
        <div className="mt-head">
          <h2>Semantic mutation testing</h2>
          <button className="as-btn" disabled={!canVerify} title="Mutation testing runs as part of verification" onClick={reverify}>
            <Play size={12} />{running ? "Running" : "Run mutation testing"}
          </button>
        </div>
        <div className={`mt-body${s.view?.stale ? " is-stale" : ""}`}>
          {running ? <p className="as-empty" role="status">{[stageLabel(stageOf(run) || "starting"), counted(run)].filter(Boolean).join(" ")}. Mutation results appear when the run reports them.</p>
            : !m ? <p className="as-empty">No mutation report.</p> : <>
              <p className="mt-summary">
                {c ? `${c.planned} mutants planned` : `${m.total} mutants evaluated`} · {m.killed} killed · {m.survived} survived
                {!c ? <b> · completeness not recorded</b> : !c.complete && <b> · PARTIAL analysis</b>}
              </p>
              {c && <p className="note">Evaluated {c.evaluated}, timeout {c.timeout}, invalid {c.invalid}, inconclusive {c.inconclusive}, untested {c.untested}, not rescored {c.not_rescored}; score over {c.score_denominator}.</p>}
              {suites.length > 0 && <AITestResults className="mt-results max-w-none" suites={suites} onRerun={canVerify ? reverify : undefined}
                command={percent(m.score) ?? "No score"}
                labels={{ passed: "caught", failed: "slipped through", skipped: "other", expected: "Original", received: "Planted", noun: "change" }} />}
              <p className="note">A surviving mutant is a gap in the tests, not a confirmed defect.</p>
            </>}
        </div>
      </section>

      <section className="mt-card" aria-label="Test generation">
        <div className="mt-head">
          <h2>Test generation</h2>
          <button className="as-btn light" disabled={!idle || !selected.length} onClick={() => { setTab("suggested"); void s.actions.proposeTests(); }}>
            Generate tests for {selected.length}
          </button>
        </div>
        <div className="mt-body">
          <div className="mt-tabs">
            <button aria-pressed={tab === "suggested"} onClick={() => setTab("suggested")}>Suggested</button>
            <button aria-pressed={tab === "own"} onClick={() => setTab("own")}>Write your own</button>
          </div>
          {tab === "own" ? (verificationOf(run) ? <AddCase /> : <p className="as-empty">Verify the candidate before adding cases.</p>)
            : !s.proposals ? <p className="as-empty">No suggestions yet.</p>
              : <>
                {!s.proposals.current && <p className="note tone-warn">These proposals are from evidence that is no longer current.</p>}
                {linked.length > 0 && <div className="mt-cases">{linked.map(box)}</div>}
                {unlinked.length > 0 && <>
                  <h3>Not linked to a specific mutant</h3>
                  <div className="mt-cases">{unlinked.map(box)}</div>
                </>}
                {!linked.length && !unlinked.length && <p className="as-empty">No test could be proposed for the selected changes.</p>}
              </>}
        </div>
      </section>
    </>
  );
}
