import { useEffect, useRef, useState } from "react";
import { Boxes, FileCode2, FlaskConical, Network, PlayCircle, RefreshCw, ShieldCheck, Terminal, Upload, X } from "lucide-react";
import { api } from "../api/client";
import type { Health, Run, TestCase } from "../api/types";
import { HeroArt } from "../components/Art";
import { RunsTable } from "../components/RunsTable";
import { EXAMPLE, exampleRecords, formatBytes } from "../lib/example";
import { parseRecords, toRecords } from "../lib/records";
import { errorText } from "../lib/runState";

const CAPS = [
  { icon: Boxes, title: "Understand", text: "Extract rules & translate" },
  { icon: Terminal, title: "Verify", text: "Execute & compare" },
  { icon: Network, title: "Challenge", text: "Mutate & generate tests" },
  { icon: ShieldCheck, title: "Review", text: "Accept / Edit / Reject" },
];

export function Home({ navigate, health = null, copyFrom = null, focusForm = false }: {
  navigate: (hash: string) => void; health?: Health | null; copyFrom?: number | null; focusForm?: boolean;
}) {
  const [name, setName] = useState("");
  const [cobol, setCobol] = useState("");
  const [filename, setFilename] = useState<string | null>(null);
  const [fileBytes, setFileBytes] = useState(0);
  const [records, setRecords] = useState("");
  const [exampleCases, setExampleCases] = useState<{ text: string; cases: TestCase[] } | null>(null);
  const [source, setSource] = useState<Run | null>(null);
  const [skipped, setSkipped] = useState(0);
  const [copyError, setCopyError] = useState<string | null>(null);
  const [createError, setCreateError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [paste, setPaste] = useState(false);
  const submitting = useRef(false);
  const formRef = useRef<HTMLElement>(null);
  const nameRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!focusForm) return;
    formRef.current?.scrollIntoView?.({ block: "start" });
    nameRef.current?.focus();
  }, [focusForm]);

  useEffect(() => {
    if (copyFrom === null) return;
    let cancelled = false;
    api.getRun(copyFrom).then((r) => {
      if (cancelled) return;
      const old = toRecords(r.test_cases ?? []);
      setSource(r); setName(`${r.name} (copy)`); setCobol(r.cobol_source); setFilename(null);
      setFileBytes(new Blob([r.cobol_source]).size); setRecords(old.text); setSkipped(old.skipped);
    }).catch((e) => { if (!cancelled) setCopyError(`Run ${copyFrom} could not be copied: ${errorText(e)}`); });
    return () => { cancelled = true; };
  }, [copyFrom]);

  async function onFile(f: File | undefined) {
    if (!f) return;
    setCobol(await f.text()); setFilename(f.name); setFileBytes(f.size); setPaste(false);
    if (!name) setName(f.name.replace(/\.(cbl|cob|cobol|txt)$/i, ""));
  }
  function removeSource() { setCobol(""); setFilename(null); setFileBytes(0); }
  function useExample() {
    const text = exampleRecords();
    setCobol(EXAMPLE.cobol); setFilename(EXAMPLE.filename); setFileBytes(new Blob([EXAMPLE.cobol]).size);
    setRecords(text); setExampleCases({ text, cases: EXAMPLE.cases }); setName((n) => n || EXAMPLE.name); setPaste(false);
  }

  const parsed = parseRecords(records);
  // The approved example keeps its case IDs and rule associations while its records are unchanged.
  const usingExample = !!exampleCases && records === exampleCases.text;
  const cases = usingExample ? exampleCases!.cases : parsed.cases;
  const errors = usingExample ? [] : parsed.errors;
  const missing = [!name.trim() && "a run name", !cobol.trim() && "COBOL source"].filter(Boolean) as string[];
  const copyWaiting = copyFrom !== null && !source && !copyError;
  const disabled = busy || missing.length > 0 || errors.length > 0 || copyWaiting;

  async function create() {
    if (submitting.current || disabled) return;
    submitting.current = true; setCreateError(null); setBusy(true);
    try {
      const r = await api.createRun({
        name: name.trim(), cobol_source: cobol,
        ...(source?.python_source ? { python_source: source.python_source } : {}),
        ...(cases.length ? { test_cases: cases } : {}),
      });
      navigate(`#/runs/${r.id}`);
    }
    catch (e) { submitting.current = false; setBusy(false); setCreateError(`The run was not created: ${errorText(e)}`); }
  }

  const size = filename ? fileBytes : new Blob([cobol]).size;
  return (
    <div className="page home-page">
      <section className="hero" aria-labelledby="hero-title">
        <div className="hero-copy">
          <p className="section-label">// 01</p>
          <h1 id="hero-title" className="headline">Modernize code.<br />Preserve behaviour.</h1>
          <div className="headline-rule" />
          <p className="lede">AI-powered modernization assurance that identifies hidden behavioural discrepancies, strengthens verification and enables evidence-backed human review.</p>
      <ul className="caps" aria-label="capabilities" style={{ listStyle: "none", padding: 0 }}>
        {CAPS.map(({ icon: I, title, text }) => (
          <li key={title} className="cap"><I size={28} strokeWidth={1.5} aria-hidden="true" /><div><b>{title}</b><span>{text}</span></div></li>
        ))}
      </ul>
        </div>
        <div className="hero-art"><HeroArt /></div>
      </section>



      <section className="panel newrun" aria-labelledby="new-title" ref={formRef}>
        <h2 id="new-title">Start a New Modernization Run</h2>
        {copyError && <p role="alert" className="error">{copyError}</p>}
        {source && <p className="notice" style={{ marginBottom: 14 }}>Copying run {source.id}. {source.python_source
          ? "Its Python candidate is kept and will not be translated again."
          : "Its COBOL will be translated."} Add at least one test record so the copy can start.
          {skipped > 0 && ` ${skipped} of its test cases are not single loan records and were left out.`}</p>}
        <div className="newrun-grid">
          <div>
            <label className="field"><span>Run name</span>
              <input aria-label="run name" ref={nameRef} value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Loan Processing Modernization" /></label>
            <div className="field">
              <span className="field-label">Legacy source</span>
              {cobol.trim() && !paste ? (
                <div className="filebox" aria-label="selected source">
                  <FileCode2 size={18} aria-hidden="true" />
                  <span className="name grow">{filename ?? "pasted source"}</span>
                  <span className="muted small">{formatBytes(size)}</span>
                  <label className="btn sm" style={{ cursor: "pointer" }}><RefreshCw size={13} aria-hidden="true" />Replace
                    <input aria-label="replace cobol file" type="file" accept=".cbl,.cob,.cobol,.txt" className="sr-only" onChange={(e) => onFile(e.target.files?.[0])} /></label>
                  <button type="button" className="iconbtn" aria-label="Remove source" onClick={removeSource}><X size={16} /></button>
                </div>
              ) : (
                <div className="dropzone">
                  <label className="btn" style={{ cursor: "pointer" }}><Upload size={15} aria-hidden="true" />Upload COBOL file
                    <input aria-label="upload cobol" type="file" accept=".cbl,.cob,.cobol,.txt" className="sr-only" onChange={(e) => onFile(e.target.files?.[0])} /></label>
                  <span className="muted small">.cbl, .cob, .cobol or .txt</span>
                </div>
              )}
              {(paste || !cobol.trim()) && (
                <textarea aria-label="cobol source" rows={3} placeholder="…or paste COBOL source" value={cobol}
                          onChange={(e) => { setCobol(e.target.value); setFilename(null); setPaste(true); }} />
              )}
              {cobol.trim() && !paste && !filename && <button type="button" className="btn sm ghost" onClick={() => setPaste(true)}>Edit pasted source</button>}
            </div>
          </div>
          <div>
            <div className="records-head">
              <label className="field-label" htmlFor="records">Initial test records</label>
              <span className="pill" aria-label="test case count">{cases.length} case{cases.length === 1 ? "" : "s"}</span>
            </div>
            <textarea id="records" aria-label="test records" rows={4} placeholder="L100|2500.00|4.00|12" value={records}
                      onChange={(e) => setRecords(e.target.value)} />
            <p className="muted small">One loan record per line: <code>ID|BALANCE|RATE|DAYS</code>. The final <code>END</code> line is added for you.</p>
            {usingExample && <p className="small"><span className="badge sample">EXAMPLE DATA</span> Approved 10-case suite with its original IDs and rule associations.</p>}
            {errors.map((e) => <p key={e} className="error small">{e}</p>)}
            {cases.length === 0 && errors.length === 0 && <p className="muted small">Without test records the run is saved but will not start.</p>}
          </div>
        </div>
        {health && !health.docker.available && (
          <p role="note" className="notice warn" style={{ marginTop: 14 }}>Docker is unavailable on the backend, so COBOL and Python cannot be executed and
            a new run cannot be verified. If Gemini is configured, starting one can still use Gemini requests.</p>
        )}
        {createError && <p role="alert" className="notice bad" style={{ marginTop: 14 }}>{createError}</p>}
        <div className="actions">
          {missing.length > 0 && <span className="muted small">Needs {missing.join(" and ")}.</span>}
          <button type="button" className="btn" onClick={useExample} disabled={busy}><FlaskConical size={15} aria-hidden="true" />Use example data</button>
          <button type="button" className="btn primary" onClick={create} disabled={disabled}>
            <PlayCircle size={15} aria-hidden="true" />{busy ? "Creating…" : "Create Run"}</button>
        </div>
      </section>

      <section className="panel runs-panel" aria-labelledby="hist-title">
        <header><h2 id="hist-title">Run history</h2><a className="small" href="#/sample">View sample dashboards (labelled sample data)</a></header>
        <RunsTable />
      </section>
    </div>
  );
}
