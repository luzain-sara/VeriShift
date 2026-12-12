import { isV1, type VerificationReport } from "../api/types";
import { ModeBadge } from "./Badges";

export function VerificationDashboard({ report }: { report: Record<string, unknown> | VerificationReport | null }) {
  if (!report) return <p className="muted">No verification report yet. It appears after COBOL and Python outputs have been compared.</p>;
  if (!isV1<VerificationReport>(report))
    return (<div><p className="muted">Untyped legacy report (no schema_version) — shown raw.</p>
      <pre>{JSON.stringify(report, null, 2)}</pre></div>);
  const r = report;
  return (
    <section aria-label="verification dashboard">
      <h3>Differential verification <ModeBadge mode={r.execution_mode} /></h3>
      <p className="muted small">Reference: original COBOL execution. Policy: {r.policy.exact ? "exact" : "normalized"}
        {r.policy.allowed_normalizations.length ? ` (${r.policy.allowed_normalizations.join(", ")})` : ""}.
        Candidate {r.candidate_sha256.slice(0, 12)}…</p>
      <div className="stats">
        <Stat label="cases" value={r.total} /><Stat label="matched" value={r.matched} />
        <Stat label="mismatched" value={r.mismatched} /><Stat label="errored" value={r.errored} />
      </div>
      <table className="tbl">
        <thead><tr><th>Case</th><th>Origin</th><th>Verdict</th><th>Differences (COBOL expected vs Python actual)</th></tr></thead>
        <tbody>
          {r.cases.map((c) => (
            <tr key={c.test_case_id} className={c.verdict === "match" ? "" : "bad"}>
              <td>{c.test_case_id}</td><td>{c.origin}</td><td>{c.verdict}</td>
              <td>
                {c.diffs.map((d, i) => (
                  <div key={i} className="diff">
                    <div className="muted small">{d.channel}{d.line ? ` line ${d.line}` : ""}</div>
                    <pre className="exp">- {JSON.stringify(d.expected)}</pre>
                    <pre className="act">+ {JSON.stringify(d.actual)}</pre>
                  </div>
                ))}
                {c.normalizations_applied.length > 0 && <div className="small">normalized: {c.normalizations_applied.join(", ")}</div>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

export function Stat({ label, value }: { label: string; value: number | string }) {
  return <div className="stat"><div className="v">{value}</div><div className="l">{label}</div></div>;
}
