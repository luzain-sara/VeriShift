import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { Health, Run } from "../api/types";
import { StatusBadge } from "../components/Badges";
import { OutcomeText } from "../components/OutcomeBanner";
import { parseRecords, SAMPLE_DESCRIPTION, SAMPLE_RECORDS, toRecords } from "../lib/records";
import { errorText } from "../lib/runState";

export function RunsList({ navigate, health = null, copyFrom = null }: {
  navigate: (hash: string) => void; health?: Health | null; copyFrom?: number | null;
}) {
  const [runs, setRuns] = useState<Run[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [copyError, setCopyError] = useState<string | null>(null);
  const [createError, setCreateError] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [cobol, setCobol] = useState("");
  const [records, setRecords] = useState("");
  const [busy, setBusy] = useState(false);
  const [source, setSource] = useState<Run | null>(null);
  const [skipped, setSkipped] = useState(0);

  useEffect(() => { api.listRuns().then(setRuns).catch((e) => setError(errorText(e))); }, []);

  useEffect(() => {
    if (copyFrom === null) return;
    let cancelled = false;
    api.getRun(copyFrom).then((r) => {
      if (cancelled) return;
      const old = toRecords(r.test_cases ?? []);
      setSource(r); setName(`${r.name} (copy)`); setCobol(r.cobol_source); setRecords(old.text); setSkipped(old.skipped);
    }).catch((e) => { if (!cancelled) setCopyError(`Run ${copyFrom} could not be copied: ${errorText(e)}`); });
    return () => { cancelled = true; };
  }, [copyFrom]);

  async function onFile(f: File | undefined) {
    if (!f) return;
    setCobol(await f.text());
    if (!name) setName(f.name.replace(/\.(cbl|cob|cobol)$/i, ""));
  }

  const { cases, errors } = parseRecords(records);
  const samples = cases.filter((c) => c.description === SAMPLE_DESCRIPTION).length;

  async function create() {
    setCreateError(null); setBusy(true);
    try {
      const r = await api.createRun({
        name, cobol_source: cobol,
        ...(source?.python_source ? { python_source: source.python_source } : {}),
        ...(cases.length ? { test_cases: cases } : {}),
      });
      navigate(`#/runs/${r.id}`);
    } catch (e) { setCreateError(`The run was not created: ${errorText(e)}`); } finally { setBusy(false); }
  }

  return (
    <div>
      <section>
        <h2>New modernization run</h2>
        {copyError && <p role="alert" className="error">{copyError}</p>}
        {source && <p className="note">Copying run {source.id}. {source.python_source
          ? "Its Python candidate is kept and will not be translated again."
          : "Its COBOL will be translated."} Add at least one test record below so the copy can start.
          {skipped > 0 && ` ${skipped} of its test cases are not single loan records and were left out.`}</p>}
        <div className="row">
          <input aria-label="run name" placeholder="run name" value={name} onChange={(e) => setName(e.target.value)} />
          <input aria-label="upload cobol" type="file" accept=".cbl,.cob,.cobol,.txt" onChange={(e) => onFile(e.target.files?.[0])} />
        </div>
        <textarea aria-label="cobol source" rows={8} placeholder="…or paste COBOL source" value={cobol}
                  onChange={(e) => setCobol(e.target.value)} />
        <h3>Test records</h3>
        <p className="muted small">One loan record per line: <code>ID|BALANCE|RATE|DAYS</code>. Each line becomes its own
          test case, and the final <code>END</code> line is added for you.</p>
        <textarea aria-label="test records" rows={5} placeholder="L100|2500.00|4.00|12" value={records}
                  onChange={(e) => setRecords(e.target.value)} />
        <div className="row">
          <button type="button" onClick={() => setRecords(SAMPLE_RECORDS.join("\n"))} disabled={!!records.trim()}>
            Use example records (sample data)</button>
          <span className="small" aria-label="test case count">{cases.length} test case{cases.length === 1 ? "" : "s"}</span>
          {samples > 0 && <span className="badge mock">{samples} SAMPLE DATA</span>}
        </div>
        {errors.map((e) => <p key={e} className="error small">{e}</p>)}
        {cases.length === 0 && errors.length === 0 &&
          <p className="muted small">Without test records the run is saved but will not start.</p>}
        {health && !health.docker.available && (
          <p role="note" className="warning">Docker is unavailable on the backend, so COBOL and Python cannot be executed and
            a new run cannot be verified. If Gemini is configured, starting one can still use Gemini requests.</p>
        )}
        {createError && <p role="alert" className="error">{createError}</p>}
        <button onClick={create} disabled={busy || !name.trim() || !cobol.trim() || errors.length > 0 || (copyFrom !== null && !source)}>
          {busy ? "Creating…" : "Create run"}</button>
      </section>
      <section>
        <h2>Runs</h2>
        {runs === null ? <p className="muted">{error ? `Runs could not be loaded: ${error}.` : "Loading…"}</p>
          : runs.length === 0 ? <p className="muted">No runs yet. Create one above, or open the sample dashboards below.</p> : (
          <table className="tbl">
            <thead><tr><th>#</th><th>Name</th><th>Status</th><th>Result</th><th>Created</th></tr></thead>
            <tbody>
              {runs.map((r) => (
                <tr key={r.id}>
                  <td>{r.id}</td><td><a href={`#/runs/${r.id}`}>{r.name}</a></td>
                  <td><StatusBadge status={r.status} /></td><td><OutcomeText run={r} /></td>
                  <td>{new Date(r.created_at).toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <p><a href="#/sample">View sample dashboards (clearly labelled sample data)</a></p>
      </section>
    </div>
  );
}
