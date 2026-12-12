import { useState } from "react";
import { api, ApiError } from "../api/client";
import type { ExecResult, ExecuteResponse, TestCase } from "../api/types";
import { ModeBadge } from "./Badges";

interface Props {
  cobolSource: string;
  pythonSource: string;
  testCases: TestCase[];
  onTestCasesChange: (tc: TestCase[]) => void;
}

/** Runs the same test cases through the sandbox for COBOL and Python and shows raw outputs.
 *  The "identical" column is a raw exact-string check for convenience only; it is NOT
 *  the differential verification verdict (that comes from the verification engine). */
export function ExecutionPanel({ cobolSource, pythonSource, testCases, onTestCasesChange }: Props) {
  const [mode, setMode] = useState<"isolated" | "batch">("isolated");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [cobol, setCobol] = useState<ExecuteResponse | null>(null);
  const [python, setPython] = useState<ExecuteResponse | null>(null);
  const [draft, setDraft] = useState("");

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

  function addCase() {
    const id = `TC${testCases.length + 1}`;
    onTestCasesChange([...testCases, { id, stdin: draft.replace(/\\n/g, "\n"), origin: "manual" }]);
    setDraft("");
  }

  const byId = (r: ExecuteResponse | null) => new Map((r?.results ?? []).map((x) => [x.test_case_id, x]));
  const cm = byId(cobol), pm = byId(python);

  return (
    <section>
      <h3>Test-case execution (sandbox)</h3>
      <div className="row">
        <input aria-label="new test case stdin" placeholder="stdin for a new case (use \n for newlines)"
               value={draft} onChange={(e) => setDraft(e.target.value)} />
        <button onClick={addCase} disabled={!draft}>Add case</button>
        <label>
          Mode{" "}
          <select aria-label="execution mode" value={mode} onChange={(e) => setMode(e.target.value as "isolated" | "batch")}>
            <option value="isolated">isolated (container per case)</option>
            <option value="batch">batch (one container; weaker isolation)</option>
          </select>
        </label>
        <button onClick={run} disabled={busy || testCases.length === 0}>{busy ? "Running…" : "Run COBOL + Python"}</button>
      </div>
      {mode === "batch" && (
        <p className="muted small">Batch mode compiles once and runs all cases in one container. It is faster but not
          equivalent to per-case container isolation.</p>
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
                <td>{tc.id}{tc.origin ? <span className="muted small"> ({tc.origin})</span> : null}</td>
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
