import { isV1, type GeneratedTest, type MutationReport } from "../api/types";
import { percent } from "../lib/evidence";
import { ModeBadge } from "./Badges";
import { Stat } from "./VerificationDashboard";

const STATUS_TONE: Record<string, string> = { killed: "ok", survived: "bad", timeout: "warn", invalid: "warn", suspected_equivalent: "warn" };

export function MutationDashboard({ report, generated, limitations = [] }: {
  report: Record<string, unknown> | MutationReport | null; generated?: GeneratedTest[]; limitations?: string[];
}) {
  if (!report) return <div className="empty"><b>Mutation analysis was not evaluated</b>Test strength is only measured when all outputs match.</div>;
  if (!isV1<MutationReport>(report))
    return (<div><p className="muted">Untyped legacy report (no schema_version) — shown raw.</p>
      <pre className="preview">{JSON.stringify(report, null, 2)}</pre></div>);
  const r = report;
  const mutLimits = limitations.filter((l) => /^M-|mutation|mutant/i.test(l));
  return (
    <section aria-label="mutation dashboard">
      <p className="muted small" style={{ marginBottom: 10 }}><ModeBadge mode={r.execution_mode} /> Mutants are temporary variants of the candidate used to measure test strength.
        A surviving mutant shows a verification gap; it is not proof that the actual candidate is defective.</p>
      <div className="stats">
        <Stat label="mutants" value={r.total} /><Stat label="killed" value={r.killed} tone="ok" />
        <Stat label="survived" value={r.survived} tone={r.survived ? "bad" : undefined} /><Stat label="timeout" value={r.timeout} />
        <Stat label="invalid" value={r.invalid} /><Stat label="suspected equivalent" value={r.suspected_equivalent} />
        <Stat label="score" value={percent(r.score) ?? "—"} />
      </div>
      <div className="tablewrap">
        <table className="tbl" aria-label="mutants">
          <thead><tr><th>Mutant</th><th>Operator</th><th>Rules</th><th>Line</th><th>Change</th><th>Status</th><th>Killed by</th></tr></thead>
          <tbody>
            {r.mutants.map((m) => (
              <tr key={m.id} className={m.status === "survived" ? "row-bad" : ""}>
                <td className="num">{m.id}</td><td>{m.operator}</td>
                <td>{m.rule_ids.length ? m.rule_ids.join(", ") : <span className="muted">no rule association</span>}</td>
                <td className="num">{m.line}</td><td><code>{m.description}</code></td>
                <td><span className={`badge ${STATUS_TONE[m.status] ?? ""}`}>{m.status.replace("_", " ")}</span></td>
                <td className="small">{m.killed_by.length ? m.killed_by.join(", ") : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {mutLimits.length > 0 && (
        <details style={{ marginTop: 12 }}><summary>Mutation limitations ({mutLimits.length})</summary>
          <ul>{mutLimits.map((l, i) => <li key={i} className="small">{l}</li>)}</ul></details>
      )}
      {generated && generated.length > 0 && <GeneratedTests generated={generated} />}
    </section>
  );
}

export function GeneratedTests({ generated }: { generated: GeneratedTest[] }) {
  return (
    <div className="tablewrap" style={{ marginTop: 14 }}>
      <table className="tbl" aria-label="generated tests">
        <thead><tr><th>Test</th><th>Targets</th><th>Rules</th><th>stdin</th><th>COBOL validation</th><th>Kills target</th><th>Accepted</th><th>Reason</th></tr></thead>
        <tbody>
          {generated.map((g) => (
            <tr key={g.id}>
              <td className="num">{g.id}</td><td className="small">{g.target_mutant_ids.join(", ")}</td><td>{g.rule_ids.join(", ") || "—"}</td>
              <td><pre className="io">{g.case.stdin}</pre></td><td>{g.cobol_status}</td>
              <td>{g.kills_target ? "yes" : "no"}</td><td>{g.accepted ? "yes" : "no"}</td><td className="small">{g.reason}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
