import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import { isV1, type EvidenceReport, type EvidenceView, type ReviewDecision, type Review, type Run, type TestCase } from "../api/types";
import { StatusBadge } from "../components/Badges";
import { CodeEditor } from "../components/CodeEditor";
import { EvidencePanel } from "../components/EvidencePanel";
import { ExecutionPanel } from "../components/ExecutionPanel";
import { MutationDashboard } from "../components/MutationDashboard";
import { ProgressPanel } from "../components/ProgressPanel";
import { ReviewPanel } from "../components/ReviewPanel";
import { RulesPanel } from "../components/RulesPanel";
import { VerificationDashboard } from "../components/VerificationDashboard";

type Tab = "workspace" | "verification" | "mutation" | "review";
export const POLL_MS = 1500;

/** Waiting for, or being processed by, the pipeline: the backend will change this run by itself. */
const isActive = (r: Pick<Run, "status" | "progress"> | null) =>
  r?.status === "running" || (r?.status === "pending" && r.progress?.stage === "queued");

export function RunWorkspace({ runId }: { runId: number }) {
  const [run, setRun] = useState<Run | null>(null);
  const [reviews, setReviews] = useState<Review[]>([]);
  const [evidence, setEvidence] = useState<EvidenceView | null>(null);
  const [tab, setTab] = useState<Tab>("workspace");
  const [python, setPython] = useState("");
  const [testCases, setTestCases] = useState<TestCase[]>([]);
  const [editor, setEditor] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const loadedPython = useRef("");

  const load = useCallback(async () => {
    try {
      const [r, rv, ev] = await Promise.all([api.getRun(runId), api.listReviews(runId), api.evidence(runId)]);
      setRun(r); setReviews(rv); setEvidence(ev);
      // Polling can reload while the user types: only replace text they have not changed.
      const previous = loadedPython.current;
      const next = r.python_source ?? "";
      loadedPython.current = next;
      setPython((p) => (p === previous ? next : p));
      setTestCases(r.test_cases ?? []);
    } catch (e) { setError(String(e)); }
  }, [runId]);

  useEffect(() => { load(); }, [load]);

  // Poll lightweight progress while the run is queued or running; reload everything when it stops.
  const active = isActive(run);
  useEffect(() => {
    if (!active) return;
    const t = setInterval(async () => {
      try {
        const p = await api.progress(runId);
        if (!isActive(p)) load();
        else setRun((r) => (r ? { ...r, status: p.status, progress: p.progress } : r));
      } catch { /* transient; next tick retries */ }
    }, POLL_MS);
    return () => clearInterval(t);
  }, [active, runId, load]);

  if (error) return <p role="alert" className="error">{error}</p>;
  if (!run) return <p className="muted">Loading run…</p>;

  const ev = isV1<EvidenceReport>(run.evidence) ? run.evidence : null;
  const verification = ev?.verification ?? run.verification;
  const mutation = ev?.mutation ?? run.mutation;
  const dirty = python !== (run.python_source ?? "");

  async function saveCandidate() {
    if (!editor.trim()) { setMsg("Enter your name to save an edit"); return; }
    const res = await api.editCandidate(runId, { python_source: python, editor: editor.trim() });
    setMsg(res.reverification === "queued"
      ? "Candidate saved. Previous evidence cleared; reverification queued."
      : "Candidate saved. Previous evidence cleared. No verification pipeline is registered yet, so reverification has NOT started.");
    await load();
  }

  async function saveTestCases(tc: TestCase[]) {
    setTestCases(tc);
    await api.updateRun(runId, { test_cases: tc });
  }

  async function decide(decision: ReviewDecision, reviewer: string, comment: string) {
    await api.addReview(runId, { reviewer, decision, comment, target: "candidate" });
    setReviews(await api.listReviews(runId));
  }

  return (
    <div>
      <header className="run-head">
        <h2>{run.name} <StatusBadge status={run.status} /></h2>
        <a className="button" href={api.exportUrl(runId)} download>Export report (JSON)</a>
      </header>
      <ProgressPanel status={run.status} progress={run.progress} />
      {evidence?.stale && <p role="alert" className="error">Stored reports are stale for the current candidate.</p>}
      <nav className="tabs" role="tablist">
        {(["workspace", "verification", "mutation", "review"] as Tab[]).map((t) => (
          <button key={t} role="tab" aria-selected={tab === t} className={tab === t ? "active" : ""} onClick={() => setTab(t)}>
            {t === "review" ? "evidence & review" : t}
          </button>
        ))}
      </nav>

      {tab === "workspace" && (
        <div>
          <div className="split">
            <CodeEditor label="COBOL (reference)" language="cobol" value={run.cobol_source} readOnly />
            <CodeEditor label="Python candidate" language="python" value={python} onChange={setPython}
                        readOnly={run.status === "running"} />
          </div>
          <div className="row">
            <input aria-label="editor name" placeholder="your name" value={editor} onChange={(e) => setEditor(e.target.value)} />
            <button onClick={saveCandidate} disabled={!dirty || run.status === "running"}>Save candidate edit</button>
            {dirty && <span className="muted small">unsaved changes — saving clears existing evidence</span>}
          </div>
          {msg && <p role="status" className="note">{msg}</p>}
          <h3>Business rules</h3>
          <RulesPanel rules={run.business_rules} />
          <ExecutionPanel cobolSource={run.cobol_source} pythonSource={python} testCases={testCases}
                          onTestCasesChange={saveTestCases} />
        </div>
      )}
      {tab === "verification" && <VerificationDashboard report={verification} />}
      {tab === "mutation" && <MutationDashboard report={mutation} generated={ev?.generated_tests} />}
      {tab === "review" && (
        <div>
          <EvidencePanel view={evidence} />
          <ReviewPanel reviews={reviews} onDecision={decide} onEdit={() => setTab("workspace")}
                       disabled={run.status === "running"}
                       acceptBlockedReason={evidence?.stale ? "evidence is stale for the current candidate; reverify first" : null} />
        </div>
      )}
    </div>
  );
}
