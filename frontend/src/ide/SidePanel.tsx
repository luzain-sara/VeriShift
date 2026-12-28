import { useEffect, useRef, useState } from "react";
import { useFollowStep } from "./Flow";
import { ArrowRight, Check, FlaskConical, LoaderCircle, Play, RefreshCw, TestTube2, Wrench } from "lucide-react";
import type { TestCase } from "../api/types";
import { useStore, type SideTab } from "../state/store";
import { Findings } from "./Findings";
import { Decide } from "./Decide";
import { FailureNote } from "./FailureNote";
import { StartTranslation } from "./StartTranslation";
import AITestResults from "../components/kokonutui/ai-test-results";
import type { TestSuite } from "../components/kokonutui/ai-test-results";
import { findings, rulesOf, status, VERDICTS } from "../lib/view";
import { behaved, caseState, caseStates, describeStates, STATE_LABELS, type CaseState } from "../lib/runState";
import { mutationOf, percent } from "../lib/evidence";
import { verificationOf, situation } from "../lib/runState";
import { COMPARING, MUTATING, counted, reported, stageOf } from "../lib/live";
import { useRuleCases } from "../lib/analysis";
import { parseCases } from "../ui/RunForm";
import { Extraction, Ingested } from "./Flow";
import type { StageRule } from "../lib/analysis";
import { go } from "../nav";
import { candidateOrigin, submittedFrom } from "../lib/provenance";
import type { RepairProposal, Run } from "../api/types";

const WIDGET: Record<CaseState, "pass" | "fail" | "skip" | "pending"> = { passed: "pass", mismatch: "fail", error: "fail", not_executed: "skip", skipped: "skip", pending: "pending" };
const CELL: Record<CaseState, string> = { passed: "ok", mismatch: "bad", error: "warn", not_executed: "dim", skipped: "dim", pending: "dim" };
const TABS: [SideTab, string][] = [["actions", "Actions"], ["evidence", "Evidence"], ["findings", "Findings"], ["review", "Review"]];

export function SidePanel({ extraction, onRule }: { extraction: Extracted; onRule: (r: StageRule) => void }) {
  const s = useStore();
  const f = findings(s.run);
  const count = f.failed.length + f.survivors.length;
  const run = s.run!;
  const stage = stageOf(run);
  const pane = useFollowStep(`${run.id}|${s.side}|${extraction.reading}|${!!run.python_source}|${run.status}|${MUTATING.includes(stage) ? "mutating" : stage}`);
  return (
    <div className="side">
      <div className="side-tabs" role="tablist" aria-label="Evidence and actions">
        {TABS.map(([id, label]) => <button key={id} role="tab" aria-selected={s.side === id} onClick={() => s.set({ side: id })}>{label}{id === "findings" && count > 0 && <i>{count}</i>}</button>)}
      </div>
      {s.view?.stale && <div className="stale" role="status"><b>Evidence is stale.</b> {s.view.stale_reasons.join(" ")}
        <button className="btn small" disabled={!!s.busy || s.running || s.unsaved || !s.run?.test_cases?.length} onClick={() => s.actions.reverify()}>Re-run verification</button></div>}
      <div className="side-body" ref={pane}>
        {s.side === "actions" && <Actions extraction={extraction} onRule={onRule} />}
        {s.side === "evidence" && <Summary />}
        {s.side === "findings" && <Findings />}
        {s.side === "review" && <Decide />}
      </div>
    </div>
  );
}

type Extracted = { rules: StageRule[]; reading: boolean; error?: string; again: () => void; notes: string[]; parsed: boolean };

/** The staged flow of an open run: what was read, converted, and then, only when asked, verified. */
function Actions({ extraction, onRule }: { extraction: Extracted; onRule: (r: StageRule) => void }) {
  const s = useStore();
  const run = s.run!;
  const where = situation(run);
  const originals = s.files.filter((f) => f.group === "original");
  const modules = s.files.filter((f) => f.group === "modern");
  const converted = !!run.python_source?.trim();
  const supplied = s.session!.versions?.versions.find((v) => v.version === s.session!.versions!.current_version)?.origin === "supplied";
  const lines = (text: string) => text.trimEnd().split("\n").length;
  return (
    <>
      <div className="wf-steps">
        <Ingested files={originals.length} lines={originals.reduce((n, f) => n + lines(f.text), 0)} />
        <Extraction rules={extraction.rules} reading={extraction.reading} error={extraction.error} notes={extraction.notes} parsed={extraction.parsed} selected={s.rule} onSelect={onRule} onAgain={extraction.again} active={extraction.reading} />
        <section data-active={(!converted && !extraction.reading) || undefined}>
          <h3>Step 3: {converted ? (supplied ? "Your Python candidate" : "Conversion complete") : run.status === "failed" ? "Conversion failed" : "Conversion readiness"}</h3>
          {converted ? <>
            {modules.map((f) => <p key={f.key} className="wf-ok"><Check size={13} />{f.path} ({lines(f.text)} lines)</p>)}
            <Provenance />
            <p className="wf-ok"><Check size={13} />{run.test_cases?.length ?? 0} test cases · Candidate v{run.candidate_version ?? 1} {s.view?.candidate_sha256?.slice(0, 8)}</p>
            <p className="note">{supplied ? "COBOL it is compared with" : "Converted scope"}: {originals.map((f) => f.path).join(", ")}.</p>
          </> : <p>{where.title}.</p>}
          {run.status === "failed" ? <FailureNote run={run} /> : !converted && where.explain && <p className="note">{where.explain}</p>}
          {!converted && run.status === "running" ? <button className="as-btn primary wf-wide" disabled>Converting...</button> : <StartTranslation />}
        </section>
        {converted && <Verification />}
      </div>
      {converted && <Challenge />}
    </>
  );
}

/** The next moves on verified code, drawn as the design's action list. */
function Challenge() {
  const s = useStore();
  const run = s.run!;
  const idle = !s.busy && run.status !== "running" && !s.unsaved;
  const survivors = findings(run).survivors.length;
  const next = !run.test_cases?.length || s.view?.stale ? "verify" : survivors ? "generate" : "verify";
  const stage = stageOf(run);
  const busy = (job: string) => s.running && (job === "mutate" ? MUTATING.includes(stage) : job === "verify" && COMPARING.includes(stage));
  const item = (job: "verify" | "mutate" | "generate", label: string, detail: string, Icon: typeof Play, off: boolean, click: () => void) => (
    <button className="action" data-next={job === next} data-running={busy(job)} disabled={!idle || off} onClick={click}>
      <i aria-hidden="true">{busy(job) ? <LoaderCircle size={15} /> : <Icon size={15} />}</i>
      <span><b>{label}</b><small>{busy(job) ? `Running ${counted(run)}, see terminal` : detail}</small></span>
      <ArrowRight className="go" size={15} aria-hidden="true" />
    </button>
  );
  const cannot = !s.view?.candidate_sha256 || !run.test_cases?.length;
  return (
    <>
      <h3>Verify and challenge</h3>
      {item("verify", "Re-run verification", "Run both programs on the same inputs", RefreshCw, cannot, () => void s.actions.reverify())}
      {item("mutate", "Run mutation testing", run.mutation ? `${survivors} survivors · runs with verification` : "Runs with verification", FlaskConical, cannot, () => void s.actions.reverify())}
      {item("generate", "Generate targeted tests", "Built from surviving mutants", TestTube2, !run.mutation, () => void s.actions.proposeTests())}
      <Proposals />
      <Repair />
    </>
  );
}

function Verification() {
  const s = useStore();
  const run = s.run!;
  // plain stdin cases are shown the way they are typed; anything richer stays as JSON
  const plain = run.test_cases?.every((c, i) => c.id === `T${i + 1}` && !c.description && !c.rule_ids?.length && !c.output_files?.length && !Object.keys(c.files ?? {}).length);
  const stored = !run.test_cases?.length ? "" : plain ? run.test_cases.map((c) => c.stdin).join("---\n") : JSON.stringify(run.test_cases, null, 2);
  const [text, setText] = useState(stored);
  useEffect(() => setText(stored), [run.id, stored]);
  const [error, setError] = useState<string | null>(null);
  const idle = !s.busy && run.status !== "running" && !s.unsaved && !s.offline;
  const sha = s.view?.candidate_sha256;
  const report = verificationOf(run);
  const current = !!report && run.status === "completed" && !s.view?.stale;
  const stage = stageOf(run);
  const live = run.status !== "completed" && !!stage && COMPARING.includes(stage);
  const mutating = MUTATING.includes(stage);
  // a long list of results is cut to what fits in one message, so keep what was already heard
  const heard = useRef<Record<string, string>>({});
  if (!live) heard.current = {};
  else for (const [id, verdict] of reported(run.progress?.message)) heard.current[id] = verdict;
  const linked = (id: string) => { const ids = run.test_cases?.find((t) => t.id === id)?.rule_ids ?? []; return ids.length ? ids : ["Not linked to a rule"]; };
  const groups = new Map<string, TestSuite["tests"]>();
  const put = (id: string, test: TestSuite["tests"][number]) => {
    for (const key of linked(id)) groups.set(key, [...(groups.get(key) ?? []), test]);
  };
  if (live) {
    const next = run.test_cases?.find((t) => !heard.current[t.id])?.id;
    for (const t of run.test_cases ?? []) {
      const verdict = heard.current[t.id] as keyof typeof VERDICTS | undefined;
      const state = verdict && caseState(verdict);
      put(t.id, { name: state === "not_executed" ? `${t.id}: ${STATE_LABELS[state]}` : !state && t.id !== next ? `${t.id}: ${STATE_LABELS.pending}` : t.id,
        status: state ? WIDGET[state] : t.id === next ? "running" : "pending",
        error: state === "mismatch" || state === "error" ? { message: VERDICTS[verdict!].label } : undefined });
    }
  } else for (const { id, state, item } of caseStates(run)) put(id, { name: WIDGET[state] === "skip" || state === "pending" ? `${id}: ${STATE_LABELS[state]}` : id, status: WIDGET[state],
    error: item && behaved(item) ? { message: VERDICTS[item.verdict].label, expected: item.cobol.stdout, received: item.python.stdout } : undefined });
  const unrun = report ? caseStates(run).filter((c) => WIDGET[c.state] === "skip" || c.state === "pending").length : 0;
  const titles = new Map(rulesOf(run).map((r) => [r.id, r.description]));
  const suites: TestSuite[] = [...groups].map(([id, tests]) => ({ id, name: [id, titles.get(id)].filter(Boolean).join(" "), tests }));
  const mutation = mutationOf(run);

  const verify = () => {
    try {
      const cases = parseCases(text);
      if (!cases.length) throw new Error("add at least one test case");
      setError(null);
      void s.actions.reverify(text.trim() === stored.trim() ? undefined : cases);
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
  };

  return (
    <section className="wf-rise" data-active={(!!run.python_source && !mutating) || undefined}>
      <h3>Step 4: Verification</h3>
      <p>Run COBOL and Python on the same inputs and compare them.</p>
      <button className="as-btn primary wf-wide" disabled={!idle || !sha || !text.trim()} onClick={verify}>
        <Play size={12} />{run.status === "running" ? "Verifying..." : "Run Verification"}
      </button>
      <details className="cases" open={!run.test_cases?.length || undefined}>
        <summary>Test cases ({run.test_cases?.length ?? 0})</summary>
        <div className="live-form">
          <label>Test cases: stdin texts separated by ---, or a JSON list<textarea aria-label="Test cases" value={text} onChange={(e) => setText(e.target.value)} spellCheck={false} placeholder={"100000\n5\n---\n100000\n16"} /></label>
        </div>
      </details>
      {error && <p className="note tone-bad" role="alert">{error}</p>}
      {live && <p className="note" role="status">{run.progress?.completed || !run.progress?.message ? `Compared ${counted(run) || `0/${run.test_cases?.length ?? 0}`}` : `Running ${run.progress.message}`}</p>}
      {suites.length > 0 && <div className={s.view?.stale ? "is-stale" : ""}>
        <AITestResults command="Verification run" suites={suites} onRerun={idle && sha ? () => void s.actions.reverify() : undefined} />
      </div>}
      {!live && report && (unrun
        ? <p className="note tone-warn">Verification incomplete: {describeStates(caseStates(run))}</p>
        : <p className="wf-ok"><Check size={13} />Behavioral verification complete: {report.matched} of {report.total} match</p>)}
      {mutating && <div className="wf-rise" data-active role="status">
        <p><LoaderCircle size={13} className="spin" /> Mutation testing {counted(run)}</p>
        <div className="wf-bar"><i style={{ transform: `scaleX(${run.progress?.total ? (run.progress.completed ?? 0) / run.progress.total : 0})` }} /></div>
        {run.progress?.message && <p className="note">{run.progress.message}</p>}
      </div>}
      {!mutating && run.status === "completed" && mutation && <p className="wf-ok"><Check size={13} />Mutation testing complete: {mutation.killed} killed, {mutation.survived} survived</p>}
      {report && <button className="as-btn wf-wide" disabled={!current} title={current ? undefined : "Needs current, completed evidence"} onClick={() => go(`/assurance?run=${run.id}`)}>Open in Assurance <ArrowRight size={13} /></button>}
    </section>
  );
}

export function Provenance() {
  const s = useStore();
  const origin = candidateOrigin(s.session!.versions);
  const client = submittedFrom(s.run!);
  if (!origin && !client) return null;
  return <p className="note" aria-label="Candidate source">{[origin, client && `submitted from ${client}`].filter(Boolean).join(", ")}.</p>;
}

/** The inputs that show the problem, with what each program actually printed. */
/** Cases where a program really answered differently or the Python failed; the backend repairs only these. */
const repairable = (run: Run) => findings(run).failed.filter((c) => c.verdict === "mismatch" || c.verdict === "python_error");

function Failing() {
  const s = useStore();
  const failed = repairable(s.run!);
  if (!failed.length) return null;
  return (
    <>
      {failed.slice(0, 3).map((c) => (
        <details key={c.test_case_id}>
          <summary>{c.test_case_id}: {c.verdict.replace(/_/g, " ")}</summary>
          <pre className="output">{`input:\n${s.run!.test_cases?.find((t) => t.id === c.test_case_id)?.stdin ?? "(not stored)"}\nCOBOL:\n${c.cobol.stdout}\nPython:\n${c.python.stdout}${c.python.stderr ? `\n${c.python.stderr}` : ""}`}</pre>
        </details>
      ))}
      {failed.length > 3 && <p className="note">{failed.length - 3} more in the Tests panel.</p>}
    </>
  );
}

/** What re-verification of an applied repair actually showed. Only a complete real execution with every case matching passes. */
export function RepairOutcome({ repair }: { repair: RepairProposal }) {
  const after = repair.verification_after;
  if (!after) return null;
  const before = repair.mismatched_before != null ? `Before: ${repair.mismatched_before} failing. ` : "";
  if (after.status === "pending") return <p className="note">{before}After: not re-verified yet.</p>;
  if (after.status === "superseded") return <p className="note">{before}The candidate has changed since this repair.</p>;
  const real = after.execution_mode === "docker";
  const passed = real && after.status === "executed" && !!after.total && after.matched === after.total;
  return (
    <p className={`note ${passed ? "tone-ok" : "tone-bad"}`} role="status">
      {before}After: {after.matched ?? 0} of {after.total ?? 0} cases match{after.status === "executed" ? "" : `, ${after.status.replace(/_/g, " ")}`}
      {real ? "" : " (not a real execution)"}. {passed ? "Still needs your approval; only the listed cases were checked." : "The repair is not verified."}
    </p>
  );
}

export function Repair() {
  const s = useStore();
  const run = s.run!;
  const idle = !s.busy && run.status !== "running" && !s.unsaved;
  const failed = repairable(run).length;
  const repairs = s.session!.repairs;
  const sha = s.view?.candidate_sha256;
  return (
    <>
      {failed > 0 && !repairs.some((r) => r.status === "proposed") && (
        <div className="proposal">
          <b>Proposed change</b>
          <p>{failed} case{failed === 1 ? " differs" : "s differ"}. Ask Gemini for a change that addresses the differences.</p>
          <Failing />
          <div className="row"><button className="btn small" disabled={!idle || !sha || repairs.some((r) => r.status === "generating")} onClick={s.actions.proposeRepair}><Wrench size={12} />Propose a repair</button></div>
        </div>
      )}
      {repairs.map((r) => (
        <div key={r.id} className="proposal">
          <b>Proposed change {r.id}: {r.status}</b>
          <p>{r.reason}{r.error_code ? ` (${r.error_code})` : ""}</p>
          {r.diff && <pre className="output">{r.diff}</pre>}
          <RepairOutcome repair={r} />
          {r.uncertainties.length > 0 && <p className="note">Uncertain: {r.uncertainties.join("; ")}</p>}
          {r.status === "proposed" && <div className="row">
            <button className="btn small" disabled={!idle} onClick={() => void s.actions.applyRepair(r.id)}>Apply Patch</button>
            <button className="btn small ghost" onClick={() => go(`/review?run=${run.id}`)}>Compare</button>
            <button className="btn small ghost" onClick={() => void navigator.clipboard?.writeText(r.diff ?? "")}>Copy</button>
            <button className="btn small ghost" disabled={!!s.busy} onClick={() => void s.actions.rejectRepair(r.id)}>Reject proposal</button>
          </div>}
        </div>
      ))}
    </>
  );
}

/** Test cases proposed from surviving mutants. */
export function Proposals() {
  const s = useStore();
  const run = s.run!;
  const idle = !s.busy && run.status !== "running" && !s.unsaved;
  return (
    <>
      {s.proposals && !s.proposals.current && <p className="note tone-warn">These proposals are from evidence that is no longer current.</p>}
      {s.proposals?.list.map((p, i) => (
        <div key={i} className="proposal">
          <b>Targets {p.target_mutant_ids.join(", ")}</b>
          <p>{p.rationale.join(" ")}</p>
          <pre className="output">{JSON.stringify(p.test_case, null, 2)}</pre>
          <button className="btn small" disabled={!idle} onClick={() => void s.actions.addCase({ origin: "generated", ...p.test_case, id: p.test_case.id ?? `G${(run.test_cases?.length ?? 0) + 1}` } as TestCase)}>Add to the suite</button>
        </div>
      ))}
    </>
  );
}

export function AddCase() {
  const s = useStore();
  const run = s.run!;
  const idle = !s.busy && run.status !== "running" && !s.unsaved;
  const [extra, setExtra] = useState("");
  const [error, setError] = useState<string | null>(null);
  const add = () => {
    try {
      const cases = parseCases(extra);
      if (cases.length !== 1) throw new Error("enter exactly one test case");
      const taken = new Set(run.test_cases?.map((t) => t.id));
      let id = cases[0].id, n = 1;
      while (!extra.trim().startsWith("[") && taken.has(id)) id = `T${++n}`;
      setError(null);
      void s.actions.addCase({ ...cases[0], id }).then((ok) => { if (ok) setExtra(""); });
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
  };
  return (
    <div className="live-form">
      <label>Add a test case: stdin text, or a JSON list with one case<textarea value={extra} onChange={(e) => setExtra(e.target.value)} spellCheck={false} /></label>
      {error && <p className="note tone-bad" role="alert">{error}</p>}
      <button className="as-btn" disabled={!idle || !extra.trim()} onClick={add}>Add case and verify again</button>
    </div>
  );
}

function Summary() {
  const s = useStore();
  const run = s.run!, view = s.view;
  const { rules, linked: linkedCases } = useRuleCases(run);
  const v = verificationOf(run), m = mutationOf(run), c = m?.completeness;
  const state = status(run, view);
  return (
    <div className={view?.stale ? "is-stale" : ""}>
      <h3>Behavioral comparison</h3>
      <p className={`tone-${state.tone}`}>{state.text}</p>
      {v && <>
        <p className="figure">{describeStates(caseStates(run))}</p>
        <div className="cells">{caseStates(run).map(({ id, state, item }) => {
          const label = `${id} ${item ? VERDICTS[item.verdict].label : STATE_LABELS[state]}`;
          return <button key={id} className={CELL[state]} title={label} aria-label={label} onClick={() => s.set({ selectedCase: id, bottom: "output", bottomOpen: true })} />;
        })}</div>
      </>}
      {v && rules.length > 0 && <>
        <h3>Rule coverage</h3>
        <table className="coverage">
          <thead><tr><th>Rule</th><th>Cases</th><th>Differ</th></tr></thead>
          <tbody>{rules.map((r) => {
            const linked = linkedCases(r.id), bad = linked.filter(behaved).length;
            return <tr key={r.id}><td title={r.title}>{r.label}</td><td>{linked.length}</td><td className={bad ? "tone-bad" : ""}>{bad}</td></tr>;
          })}</tbody>
        </table>
      </>}
      <h3>Trust and approval</h3>
      {view ? <>
        <p>{view.trust.server_generated ? "Produced by this server's pipeline." : "Not produced by this server: do not treat it as verified."}</p>
        <p>{view.trust.approval_eligible ? "Eligible for approval." : "Not eligible for approval."}</p>
        <ul className="plain">{view.trust.approval_blockers.map((b) => <li key={b} className="tone-warn">{b}</li>)}</ul>
        <p className="mono">candidate {view.candidate_sha256 ?? "none"}<br />evidence revision {view.trust.evidence_revision ?? "none"}<br />execution {view.execution_modes.join(", ") || "none"}</p>
      </> : <p className="note">Not loaded.</p>}
      <h3>Mutation testing</h3>
      {!m ? <p className="note">No mutation report.</p> : <>
        {!c ? <p className="tone-warn">Completeness was not recorded: this score may be partial.</p>
          : !c.complete && <p className="tone-warn">Partial analysis{c.limit_reached ? ": the mutant limit was reached" : ""}. This is not a complete mutation score.</p>}
        <p className="figure"><b>{m.killed}</b> of {c?.planned ?? m.total} {c ? "planned" : "evaluated"} mutants killed{m.score !== null && `, score ${percent(m.score)}`}{c && ` over ${c.score_denominator} scored`}</p>
        {c && <p className="note">evaluated {c.evaluated} · survived {c.survived} · timeout {c.timeout} · invalid {c.invalid} · inconclusive {c.inconclusive} · untested {c.untested} · not rescored {c.not_rescored}</p>}
      </>}
      <button className="btn small ghost" onClick={() => go(`/assurance?run=${run.id}`)}>Open Assurance</button>
    </div>
  );
}
