import { isV1, type GeneratedTest, type MutationReport } from "../api/types";
import { ModeBadge } from "./Badges";
import { Stat } from "./VerificationDashboard";

export function MutationDashboard({ report, generated }: {
  report: Record<string, unknown> | MutationReport | null; generated?: GeneratedTest[];
}) {
  if (!report) return <p className="muted">No mutation report yet. Test strength is only measured when all outputs match.</p>;
  if (!isV1<MutationReport>(report))
    return (<div><p className="muted">Untyped legacy report (no schema_version) — shown raw.</p>
      <pre>{JSON.stringify(report, null, 2)}</pre></div>);
  const r = report;
  return (
    <section aria-label="mutation dashboard">
      <h3>Mutation testing <ModeBadge mode={r.execution_mode} /></h3>
      <p className="note">Mutants are temporary variants of the candidate used to measure test strength. A surviving mutant
        shows a verification gap; it is not proof that the actual candidate is defective.</p>
      <div className="stats">
        <Stat label="mutants" value={r.total} /><Stat label="killed" value={r.killed} />
        <Stat label="survived" value={r.survived} /><Stat label="timeout" value={r.timeout} />
        <Stat label="invalid" value={r.invalid} />
        <Stat label="score" value={r.score === null ? "—" : `${(r.score * 100).toFixed(1)}%`} />
      </div>
      <table className="tbl">
        <thead><tr><th>Mutant</th><th>Operator</th><th>Rules</th><th>Line</th><th>Change</th><th>Status</th><th>Killed by</th></tr></thead>
        <tbody>
          {r.mutants.map((m) => (
            <tr key={m.id} className={m.status === "survived" ? "bad" : ""}>
              <td>{m.id}</td><td>{m.operator}</td><td>{m.rule_ids.join(", ")}</td><td>{m.line}</td>
              <td><code>{m.description}</code></td><td>{m.status}</td><td>{m.killed_by.join(", ") || "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {generated && generated.length > 0 && (
        <>
          <h4>Targeted generated tests</h4>
          <table className="tbl">
            <thead><tr><th>Test</th><th>Targets</th><th>Rules</th><th>stdin</th><th>COBOL validation</th><th>Kills target</th><th>Accepted</th><th>Reason</th></tr></thead>
            <tbody>
              {generated.map((g) => (
                <tr key={g.id}>
                  <td>{g.id}</td><td>{g.target_mutant_ids.join(", ")}</td><td>{g.rule_ids.join(", ")}</td>
                  <td><pre>{g.case.stdin}</pre></td><td>{g.cobol_status}</td>
                  <td>{g.kills_target ? "yes" : "no"}</td><td>{g.accepted ? "yes" : "no"}</td><td>{g.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </section>
  );
}
