import { useState } from "react";
import { api, ApiError } from "../api/client";
import type { ExecResult, ExecuteResponse, TestCase } from "../api/types";
import { errorText } from "../lib/runState";
import { ModeBadge } from "./Badges";

interface Props {
  cobolSource: string;
  pythonSource: string;
  testCases: TestCase[];
  /** Rejects when the change could not be saved. */
  onTestCasesChange: (tc: TestCase[]) => void | Promise<void>;
  /** The pipeline is using the test cases, and its result would overwrite a change. */
  locked?: boolean;
}

/** Runs the same test cases through the sandbox for COBOL and Python and shows raw outputs.
 *  The "identical" column is a raw exact-string check for convenience only; it is NOT
 *  the differential verification verdict (that comes from the verification engine). */
export function ExecutionPanel({ cobolSource, pythonSource, testCases, onTestCasesChange, locked = false }: Props) {
  const [mode, setMode] = useState<"isolated" | "batch">("isolated");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [cobol, setCobol] = useState<ExecuteResponse | null>(null);
  const [python, setPython] = useState<ExecuteResponse | null>(null);
  const [draft, setDraft] = useState("");
  const [saving, setSaving] = useState(false);

  async function run() {
    setBusy(true); setError(null);
    try {
      const [c, p] = await Promise.all([
        api.execute({ language: "cobol", source: cobolSource, test_cases: testCases, mode }),
        pythonSource.trim()
          ? api.execute({ language: "python", source: pythonSource, test_cases: testCases, mode })
          : Promise.resolve(null),
      ]);
      setCobol(c); setPython(p);
    } catch (e) {
      setError(e instanceof ApiError ? `${e.status}: ${e.message}` : String(e));
    } finally { setBusy(false); }
  }

  async function addCase() {
    let n = testCases.length + 1;
    while (testCases.some((t) => t.id === `TC${n}`)) n++;
    setSaving(true); setError(null);
    try {
      await onTestCasesChange([...testCases, { id: `TC${n}`, stdin: draft.replace(/\\n/g, "\n"), origin: "manual" }]);
      setDraft("");
    } catch (e) { setError(`The test case was not saved: ${errorText(e)}`); } finally { setSaving(false); }
  }

  const byId = (r: ExecuteResponse | null) => new Map((r?.results ?? []).map((x) => [x.test_case_id, x]));
  const cm = byId(cobol), pm = byId(python);

  return (
    <section>
      <h3 style={{ margin: "10px 0" }}>Test-case execution (sandbox)</h3>
      <div className="row">
        <input aria-label="new test case stdin" placeholder="stdin for a new case (use \n for newlines)"
               value={draft} disabled={locked || saving} onChange={(e) => setDraft(e.target.value)} />
        <button type="button" className="btn sm" onClick={addCase} disabled={!draft || locked || saving}>Add case</button>
        <label>
          Mode{" "}
          <select aria-label="execution mode" value={mode} onChange={(e) => setMode(e.target.value as "isolated" | "batch")}>
            <option value="isolated">isolated (container per case)</option>
            <option value="batch">batch (compile once, container per case)</option>
          </select>
        </label>
        <button type="button" className="btn sm primary" onClick={run} disabled={busy || testCases.length === 0}>{busy ? "Running…" : "Run COBOL + Python"}</button>
      </div>
      <p className="muted small">{locked
        ? "Test cases cannot be changed while the run is waiting or in progress."
        : "Adding a case clears the current results and verifies the run again with all test cases. Earlier decisions stop being current."}</p>
      {mode === "batch" && (
        <p className="muted small">Batch mode compiles COBOL once, then executes each test case in its own
          isolated container.</p>
      )}
      {error && <p role="alert" className="error">{error}</p>}
      {cobol?.compile && cobol.compile.status !== "ok" && cobol.compile.status !== "not_applicable" && (
        <p className="error">COBOL compile: {cobol.compile.status}<pre>{cobol.compile.stderr}</pre></p>
      )}
      <table className="tbl">
        <thead><tr><th>Case</th><th>stdin</th><th>COBOL</th><th>Python</th><th title="raw exact string check, not a verification verdict">identical?</th></tr></thead>
        <tbody>
          {testCases.map((tc) => {
            const c = cm.get(tc.id), p = pm.get(tc.id);
            const same = c && p && c.status === "ok" && p.status === "ok" && !c.truncated && !p.truncated
              ? c.stdout === p.stdout && JSON.stringify(c.output_files) === JSON.stringify(p.output_files) : null;
            return (
              <tr key={tc.id}>
                <td>{tc.id}{tc.origin ? <span className="muted small"> ({tc.origin})</span> : null}
                  {tc.description && <div className="muted small">{tc.description}</div>}</td>
                <td><pre>{tc.stdin}</pre></td>
                <td><ResultCell r={c} /></td>
                <td><ResultCell r={p} /></td>
                <td>{same === null ? "—" : same ? "yes (exact)" : "NO"}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </section>
  );
}

function ResultCell({ r }: { r: ExecResult | undefined }) {
  if (!r) return <span className="muted">not run</span>;
  return (
    <div>
      <span className={`badge exec-${r.status}`}>{r.status}</span>{" "}
      {r.status === "infra_error"
        ? <span className="badge unknown" title="The sandbox did not run this program">not executed</span>
        : <ModeBadge mode={r.execution_mode} />}
      {r.truncated && <span className="badge mock">TRUNCATED</span>}
      <pre>{r.stdout}</pre>
      {r.stderr && <pre className="stderr">{r.stderr}</pre>}
    </div>
  );
}
