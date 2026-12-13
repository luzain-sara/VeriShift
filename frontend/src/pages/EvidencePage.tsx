import { useMemo, useState } from "react";
import { ArrowLeft, Clock3, Code2, Download, FileText, FlaskConical, Layers, ListChecks, Network } from "lucide-react";
import { api } from "../api/client";
import type { ReviewDecision } from "../api/types";
import { StatusBadge, ModeBadge } from "../components/Badges";
import { CodeEditor } from "../components/CodeEditor";
import { GeneratedTests, MutationDashboard } from "../components/MutationDashboard";
import { ReviewPanel } from "../components/ReviewPanel";
import { PipelineStages } from "../components/PipelineStages";
import { RuleMapList } from "../components/RuleMap";
import { TabPanel, Tabs } from "../components/Tabs";
import {
  currentDecision, decisionLabel, elapsedSeconds, evidenceOf, gapRows, keyFindings, mappingCoverage, mutationOf, percent, ruleMappings,
} from "../lib/evidence";
import { cobolName, pythonName } from "../lib/resources";
import { acceptBlocked, outcome, verificationOf } from "../lib/runState";
import type { RunSession } from "../lib/useRunSession";

type Tab = "overview" | "tests" | "mutation" | "artifacts";

function Metric({ icon, label, value, total, sub, tone }: { icon: React.ReactNode; label: string; value: string | null; total?: string; sub: string; tone?: "ok" }) {
  return (
    <div className={`metric ${value === null ? "na" : tone ?? ""}`} role="group" aria-label={label}>
      <div className="mh">{icon}{label}</div>
      <div className="mv">{value === null ? "Not evaluated" : <>{value}{total && <small> / {total}</small>}</>}</div>
      <div className="ms">{sub}</div>
    </div>
  );
}

export function EvidencePage({ runId, session, navigate }: { runId: number; session: RunSession; navigate: (h: string) => void }) {
  const { run, evidence, reviews, error, setReviews } = session;
  const [tab, setTab] = useState<Tab>("overview");
  const [rule, setRule] = useState<string | null>(null);
  const [artifact, setArtifact] = useState<string | null>(null);
  const mappings = useMemo(() => ruleMappings(run?.business_rules), [run?.business_rules]);
  const selected = mappings.find((m) => m.rule.id === rule) ?? null;
  const cobolHl = useMemo(() => selected?.cobolLines ?? [], [selected]);
  const pyHl = useMemo(() => selected?.pythonLines ?? [], [selected]);

  if (!run) return error ? <div className="page"><p role="alert" className="notice bad">This run could not be loaded: {error}</p></div>
    : <div className="page"><p className="loading">Loading evidence…</p></div>;

  const ev = evidenceOf(run), ver = verificationOf(run), mut = mutationOf(run);
  const gen = ev?.generated_tests ?? [];
  const cov = mappingCoverage(run.business_rules);
  const decision = currentDecision(reviews);
  const out = outcome(run, evidence?.stale ?? false);
  const blocked = acceptBlocked(run, evidence, false);
  const elapsed = elapsedSeconds(run);
  const mock = ver?.execution_mode === "mock";
  const survivors = gapRows(run).length;
  const hasCandidate = !!run.python_source?.trim();
  const busyReason = run.status === "running" || run.status === "pending" ? "the run is still in progress."
    : !hasCandidate && run.status !== "failed" ? "there is no Python candidate." : null;

  const unresolved = [
    survivors > 0 && `${survivors} surviving mutant${survivors === 1 ? "" : "s"} not detected by the tests${gen.length === 0 ? " and no generated tests" : ""}.`,
    cov.total > 0 && cov.mapped < cov.total && `${cov.total - cov.mapped} of ${cov.total} business rules have no Python mapping.`,
    (ev?.unsupported_constructs.length ?? 0) > 0 && `Unsupported constructs: ${ev!.unsupported_constructs.map((u) => u.construct).join(", ")}.`,
  ].filter(Boolean) as string[];

  async function decide(d: ReviewDecision, reviewer: string, comment: string) {
    await api.addReview(runId, { reviewer, decision: d, comment, target: "candidate" });
    setReviews(await api.listReviews(runId));
  }

  const logs = (ver?.cases ?? []).flatMap((c) => [["COBOL", c.cobol], ["Python", c.python]] as const)
    .filter(([, x]) => x && (x.status !== "ok" || x.stderr));
  const artifacts = [
    ev && { id: "evidence", label: "Evidence report", value: ev },
    ver && { id: "verification", label: "Verification report", value: ver },
    mut && { id: "mutation", label: "Mutation report", value: mut },
  ].filter(Boolean) as { id: string; label: string; value: unknown }[];
  const open = artifacts.find((a) => a.id === artifact);

  return (
    <div className="page evidence-page">
      <nav className="crumbs" aria-label="breadcrumb">
        <a href="#/">Runs</a><span aria-hidden="true">›</span>
        <a href={`#/runs/${runId}`}>{run.name}</a><span aria-hidden="true">›</span>
        <span aria-current="page">Inspect Evidence</span>
      </nav>
      <header className="ev-head">
        <div className="ev-title">
          <div className="ico"><Layers size={28} aria-hidden="true" /></div>
          <div><h1>Inspect Evidence</h1>
            <p className="muted">Explore results, validate behaviour and make a review decision.</p></div>
        </div>
        <div className="ws-actions">
          <a className="btn" href={`#/runs/${runId}`}><ArrowLeft size={15} aria-hidden="true" />Back to Run</a>
          <a className="btn" href={api.exportUrl(runId)} download><Download size={15} aria-hidden="true" />Export Evidence (JSON)</a>
        </div>
      </header>
      {error && <p role="alert" className="notice bad" style={{ marginBottom: 16 }}>The latest state could not be loaded: {error}. This page may be out of date.</p>}

      <div className="ev-layout">
        <div className="evidence-main" style={{ minWidth: 0 }}>
          <section className="panel runsum" aria-label="run summary">
            <div className="summary-name"><b title={run.name}>{run.name}</b><span className="sum-meta"><span className="l mono">Run ID: #R-{String(run.id).padStart(3, "0")}</span><ModeBadge mode={ev?.execution_mode ?? ver?.execution_mode} /></span></div>
            <div><StatusBadge status={run.status} /><span className="l" style={{ display: "block" }}>{decision ? decisionLabel(decision.decision) : run.status === "completed" ? "Awaiting review" : "Not reviewable"}</span></div>
            <div className="summary-stat"><Clock3 size={23} aria-hidden="true" /><span><b>{elapsed !== null ? `${elapsed.toFixed(1)} s` : "—"}</b><span className="l">{elapsed !== null ? "Created to ready" : "Duration not recorded"}</span></span></div>
            <div className="summary-stat"><Layers size={24} aria-hidden="true" /><span><b>{run.test_cases?.length ?? 0} cases</b><span className="l">Test suite</span></span></div>
          </section>
          <PipelineStages run={run} reviews={reviews} />

          {evidence?.stale && (
            <p role="alert" className="notice bad" style={{ marginBottom: 16 }}><b>Evidence is stale</b>{evidence.stale_reasons.join("; ")}. Reverification is required before approval.</p>)}
          {mock && <p className="notice warn" style={{ marginBottom: 16 }}><b>Mock results</b>No real program was executed for this evidence.</p>}
          {run.status === "failed" && <p className="notice bad" role="alert" style={{ marginBottom: 16 }}><b>This run failed</b>The evidence below is incomplete. See the workspace for the failure explanation.</p>}

          <Tabs label="evidence sections" idPrefix="ev" solid active={tab} onChange={(t) => setTab(t as Tab)} tabs={[
            { id: "overview", label: "Evidence Overview", icon: <Layers size={19} aria-hidden="true" /> },
            { id: "tests", label: "Generated Tests", count: gen.length, icon: <FileText size={19} aria-hidden="true" /> },
            { id: "mutation", label: "Mutation Analysis", icon: <FlaskConical size={19} aria-hidden="true" /> },
            { id: "artifacts", label: "Artifacts & Logs", icon: <FileText size={19} aria-hidden="true" /> },
          ]} />
          <TabPanel active={tab} idPrefix="ev">
            {tab === "overview" && (
              <>
                <div className="metrics" style={{ marginTop: 0 }}>
                  <Metric icon={<ListChecks size={17} aria-hidden="true" />} label="Verification" value={ver ? String(ver.matched) : null} total={ver ? String(ver.total) : undefined}
                          sub={ver ? "Matched cases" : "No verification report"} tone={ver && ver.matched === ver.total && !ver.errored ? "ok" : undefined} />
                  <Metric icon={<FlaskConical size={17} aria-hidden="true" />} label="Mutation Score" value={mut ? percent(mut.score) : null}
                          sub={mut ? `${mut.killed} killed / ${mut.total} total` : "Mutation analysis not run"} />
                  <Metric icon={<Layers size={17} aria-hidden="true" />} label="Generated Tests" value={ev ? String(gen.length) : null}
                          sub={gen.length ? "Tests that target survivors" : ev ? "No new tests generated" : "No evidence report"} />
                  <Metric icon={<Network size={17} aria-hidden="true" />} label="Rule Mapping" value={cov.total ? String(cov.mapped) : null} total={cov.total ? String(cov.total) : undefined}
                          sub={cov.total ? "Rules mapped to code" : "No business rules extracted"} />
                </div>
                <div className="inspection-grid"><section className="comparison-panel" aria-label="candidate comparison">
                  <header className="comparison-title"><Code2 size={23} aria-hidden="true" /><h2>Candidate Comparison</h2><span className="small muted">Read only</span></header>
                <div className="compare">
                  <CodeEditor label="COBOL evidence" language="cobol" value={run.cobol_source} readOnly height="clamp(220px, 27vh, 300px)" filename={cobolName(run)} highlight={cobolHl} />
                  <CodeEditor label="Python evidence" language="python" value={run.python_source ?? ""} readOnly height="clamp(220px, 27vh, 300px)" filename={pythonName(run)} highlight={pyHl}
                              emptyTitle="No Python candidate" emptyText="This run has no generated Python." />
                </div></section>
                  <RuleMapList mappings={mappings} selected={rule} onSelect={setRule} />
                </div>
                <p className="muted small" style={{ marginTop: 8 }}>The two listings are different languages; line highlights show rule locations, not proof of equivalent behaviour.
                  Equivalence is only evidenced by the executed comparisons.</p>
              </>
            )}
            {tab === "tests" && (gen.length ? <GeneratedTests generated={gen} /> : (
              <div className="empty"><b>No generated tests</b>
                {survivors > 0 ? "Tests are only generated for surviving mutants with a source-linked rule association. No guessed tests are created."
                  : mut ? "There were no surviving mutants to target." : "Mutation analysis has not produced results to generate tests from."}</div>))}
            {tab === "mutation" && <MutationDashboard report={mut} generated={gen} limitations={ev?.limitations} />}
            {tab === "artifacts" && (
              <div>
                <h2 style={{ fontSize: 16, marginBottom: 8 }}>Stored artifacts</h2>
                {artifacts.length === 0 ? <div className="empty"><b>No artifacts stored</b>Reports appear after the pipeline has run.</div> : (
                  <table className="tbl center" aria-label="artifacts">
                    <tbody>{artifacts.map((a) => (
                      <tr key={a.id}><td>{a.label}</td><td style={{ textAlign: "right" }}>
                        <button type="button" className="btn sm" onClick={() => setArtifact(artifact === a.id ? null : a.id)} aria-expanded={artifact === a.id}>
                          {artifact === a.id ? "Hide" : "View"}</button></td></tr>))}
                      <tr><td>Full run record</td><td style={{ textAlign: "right" }}><a className="btn sm" href={api.exportUrl(runId)} download>Download JSON</a></td></tr>
                    </tbody>
                  </table>)}
                {open && <pre className="preview" style={{ marginTop: 10 }} aria-label={`${open.label} content`}>{JSON.stringify(open.value, null, 2)}</pre>}
                <h2 style={{ fontSize: 16, margin: "18px 0 8px" }}>Execution logs</h2>
                {logs.length === 0 ? <p className="muted small">No execution errors or error output were recorded.</p> : (
                  <ul className="reslist">{logs.map(([who, x], i) => (
                    <li key={i} className="small"><b>{who}</b> <span className="mono">{x!.test_case_id}</span> {x!.status}{x!.stderr && <pre className="stderr">{x!.stderr}</pre>}</li>))}</ul>)}
                <h2 style={{ fontSize: 16, margin: "18px 0 8px" }}>Pipeline progress</h2>
                <p className="small">{run.progress ? <>Stage <span className="mono">{run.progress.stage}</span> — {run.progress.message}
                  {run.progress.updated_at && <span className="muted"> ({new Date(run.progress.updated_at).toLocaleString()})</span>}</> : "No progress was recorded."}</p>
              </div>
            )}
          </TabPanel>
        </div>

        <ReviewPanel reviews={reviews} onDecision={decide} onEdit={() => navigate(`#/runs/${runId}?edit=1`)} mock={mock}
                     acceptBlockedReason={blocked} busyReason={busyReason} editBlockedReason={hasCandidate ? null : "there is no Python candidate to edit."}
                     outcome={out}
                     findings={keyFindings(run, evidence)} unresolved={unresolved} limitations={ev?.limitations ?? []} />
      </div>
    </div>
  );
}
