import { useEffect, useMemo, useRef, useState } from "react";
import { Download, Pencil, ShieldCheck, Undo2 } from "lucide-react";
import { api } from "../api/client";
import type { TestCase } from "../api/types";
import { StatusBadge } from "../components/Badges";
import { CodeEditor } from "../components/CodeEditor";
import { ExecutionPanel } from "../components/ExecutionPanel";
import { MutationDashboard } from "../components/MutationDashboard";
import { PipelineStages } from "../components/PipelineStages";
import { ProgressPanel } from "../components/ProgressPanel";
import { RuleChips } from "../components/RuleMap";
import { TabPanel, Tabs } from "../components/Tabs";
import { VerificationDashboard } from "../components/VerificationDashboard";
import { EvidenceSummary, GapsPanel } from "../components/Workbench";
import { evidenceOf, gapRows, mutationOf, ruleMappings } from "../lib/evidence";
import { cobolName, pythonName } from "../lib/resources";
import { errorText, verificationOf } from "../lib/runState";
import type { RunSession } from "../lib/useRunSession";

export { POLL_MS } from "../lib/useRunSession";
type Tab = "gaps" | "results" | "mutation" | "preview";
const TABS: Tab[] = ["gaps", "results", "mutation", "preview"];

export function RunWorkspace({ runId, session, navigate, initialTab = null, startEditing = false }: {
  runId: number; session: RunSession; navigate: (hash: string) => void; initialTab?: string | null; startEditing?: boolean;
}) {
  const { run, evidence, reviews, error, noPipeline, setNoPipeline, setRun, active, reload } = session;
  const [tab, setTab] = useState<Tab>(TABS.includes(initialTab as Tab) ? (initialTab as Tab) : "gaps");
  const [python, setPython] = useState("");
  const [editing, setEditing] = useState(startEditing);
  const [editor, setEditor] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [rule, setRule] = useState<string | null>(null);
  const loadedPython = useRef("");
  const bench = useRef<HTMLDivElement>(null);

  useEffect(() => { if (TABS.includes(initialTab as Tab)) { setTab(initialTab as Tab); bench.current?.scrollIntoView?.({ block: "start" }); } }, [initialTab]);

  // Polling can reload while the user types: only replace text they have not changed.
  const serverPython = run?.python_source ?? "";
  useEffect(() => {
    const previous = loadedPython.current;
    loadedPython.current = serverPython;
    setPython((p) => (p === previous ? serverPython : p));
  }, [serverPython]);

  const mappings = useMemo(() => ruleMappings(run?.business_rules), [run?.business_rules]);
  const selected = mappings.find((m) => m.rule.id === rule) ?? null;
  const cobolHl = useMemo(() => selected?.cobolLines ?? [], [selected]);
  const pyHl = useMemo(() => selected?.pythonLines ?? [], [selected]);

  if (!run) return error ? <div className="page"><p role="alert" className="notice bad">This run could not be loaded: {error}</p></div>
    : <div className="page"><p className="loading">Loading run…</p></div>;

  const dirty = python !== serverPython;
  const ev = evidenceOf(run);
  const verification = ev?.verification ?? run.verification;
  const mutation = mutationOf(run) ?? run.mutation;
  const running = run.status === "running";
  const gaps = gapRows(run).length;

  async function saveCandidate() {
    if (!editor.trim()) { setMsg("Enter your name to save an edit"); return; }
    setSaving(true); setMsg(null); setSaveError(null);
    let res;
    try {
      res = await api.editCandidate(runId, { python_source: python, editor: editor.trim() });
    } catch (e) {
      setSaveError(`The candidate was not saved: ${errorText(e)}. Your changes are still in the editor.`);
      return;
    } finally { setSaving(false); }
    setNoPipeline(res.reverification !== "queued");
    setMsg(res.reverification === "queued"
      ? "Candidate saved. Previous evidence cleared; reverification queued."
      : "Candidate saved. Previous evidence cleared. No verification pipeline is registered yet, so reverification has NOT started.");
    setEditing(false);
    await reload();
  }

  async function saveTestCases(tc: TestCase[]) {
    const saved = await api.updateRun(runId, { test_cases: tc });
    setRun(saved); // the server cleared the old results and queued verification
    setNoPipeline(false);
    setMsg("Test case saved. Previous results cleared; verification of all test cases queued.");
    await reload();
  }

  function inspect() {
    if (dirty && !window.confirm("You have unsaved changes to the candidate. Leave without saving?")) return;
    navigate(`#/runs/${runId}/evidence`);
  }
  function undo() { setPython(serverPython); setEditing(false); }

  const hasCandidate = !!serverPython.trim() || !!python.trim();
  const emptyText = run.status === "failed" ? "The run failed before a candidate was produced."
    : run.status === "completed" ? "This run finished without a Python candidate."
    : "The candidate appears here once Gemini has translated the COBOL.";
  return (
    <div className="page workspace-page">
      <header className="ws-head">
        <div>
          <p className="section-label" style={{ marginBottom: 6 }}>// 02 &nbsp;MODERNIZATION WORKSPACE</p>
          <h1><span className="run-title" title={run.name}>{run.name}</span><StatusBadge status={run.status} /></h1>
          <div className="meta"><span>Run ID: #R-{String(run.id).padStart(3, "0")}</span><span>·</span><span>Created {new Date(run.created_at).toLocaleString()}</span></div>
        </div>
        <div className="ws-actions">
          <a className="btn" href={api.exportUrl(runId)} download><Download size={15} aria-hidden="true" />Export report (JSON)</a>
          <button type="button" className="btn dark" onClick={inspect}><ShieldCheck size={15} aria-hidden="true" />Inspect Evidence</button>
        </div>
      </header>

      {error && <p role="alert" className="notice bad" style={{ marginBottom: 16 }}>The latest state could not be loaded: {error}. This page may be out of date.</p>}
      <ProgressPanel run={run} noPipeline={noPipeline} />
      <PipelineStages run={run} reviews={reviews} />

      <RuleChips mappings={mappings} selected={rule} onSelect={setRule} />
      <div className="editors">
        <CodeEditor label="COBOL (reference)" language="cobol" value={run.cobol_source} readOnly filename={cobolName(run)} highlight={cobolHl} height="clamp(260px, 34vh, 360px)" />
        <div>
          <CodeEditor label="Python candidate" language="python" value={python} onChange={setPython} filename={pythonName(run)}
                      readOnly={!editing || running} highlight={pyHl} emptyTitle="No Python candidate" emptyText={emptyText} height="clamp(260px, 34vh, 360px)" />
        </div>
      </div>
      <div className="save-row">
        {!editing
          ? <button type="button" className="btn edit" onClick={() => setEditing(true)} disabled={running || !hasCandidate}><Pencil size={15} aria-hidden="true" />Edit candidate</button>
          : (
            <>
              <input aria-label="editor name" placeholder="your name" value={editor} onChange={(e) => setEditor(e.target.value)} />
              <button type="button" className="btn primary" onClick={saveCandidate} disabled={!dirty || saving || running}>{saving ? "Saving…" : "Save candidate edit"}</button>
              <button type="button" className="btn" onClick={undo} disabled={saving}><Undo2 size={15} aria-hidden="true" />Cancel</button>
              {dirty && <span className="muted small">unsaved changes — saving clears existing evidence</span>}
            </>
          )}
        {running && <span className="muted small">The candidate cannot be edited while the run is in progress.</span>}
      </div>
      {saveError && <p role="alert" className="notice bad" style={{ marginTop: 10 }}>{saveError}</p>}
      {msg && <p role="status" className="notice" style={{ marginTop: 10 }}>{msg}</p>}

      <div className="workbench" ref={bench}>
        <Tabs label="evidence workbench" idPrefix="wb" active={tab} onChange={(t) => setTab(t as Tab)} tabs={[
          { id: "gaps", label: "Verification Gaps", count: mutation ? gaps : undefined },
          { id: "results", label: "Test Results", count: verificationOf(run)?.total },
          { id: "mutation", label: "Mutation Analysis" },
          { id: "preview", label: "Evidence Preview" },
        ]} />
        <TabPanel active={tab} idPrefix="wb" scroll>
          {tab === "gaps" && <GapsPanel run={run} />}
          {tab === "results" && (
            <>
              <VerificationDashboard report={verification} />
              <details style={{ marginTop: 16 }}>
                <summary><b>Sandbox runner</b> — run COBOL and Python on the test cases</summary>
                <ExecutionPanel cobolSource={run.cobol_source} pythonSource={python} testCases={run.test_cases ?? []}
                                onTestCasesChange={saveTestCases} locked={active} />
              </details>
            </>
          )}
          {tab === "mutation" && <MutationDashboard report={mutation} generated={ev?.generated_tests} limitations={ev?.limitations} />}
          {tab === "preview" && <EvidenceSummary run={run} view={evidence} onInspect={inspect} />}
        </TabPanel>
      </div>
    </div>
  );
}
