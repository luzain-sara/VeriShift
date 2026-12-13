import { isV1, type CaseComparison, type VerificationReport } from "../api/types";
import { ModeBadge } from "./Badges";

const VERDICT: Record<CaseComparison["verdict"], { label: string; tone: string }> = {
  match: { label: "Match", tone: "ok" },
  mismatch: { label: "Mismatch", tone: "bad" },
  cobol_error: { label: "COBOL error", tone: "bad" },
  python_error: { label: "Python error", tone: "bad" },
  infra_error: { label: "Not executed", tone: "warn" },
  truncated: { label: "Truncated", tone: "warn" },
};

export function VerificationDashboard({ report }: { report: Record<string, unknown> | VerificationReport | null }) {
  if (!report) return <div className="empty"><b>No verification report yet</b>It appears after COBOL and Python outputs have been compared.</div>;
  if (!isV1<VerificationReport>(report))
    return (<div><p className="muted">Untyped legacy report (no schema_version) — shown raw.</p>
      <pre className="preview">{JSON.stringify(report, null, 2)}</pre></div>);
  const r = report;
  return (
    <section aria-label="verification dashboard">
      <p className="muted small" style={{ marginBottom: 10 }}>
        <ModeBadge mode={r.execution_mode} /> Reference: original COBOL execution. Policy: {r.policy.exact ? "exact" : "normalized"}
        {r.policy.allowed_normalizations.length ? ` (${r.policy.allowed_normalizations.join(", ")})` : ""}.
        Candidate <span className="mono">{r.candidate_sha256.slice(0, 12)}…</span></p>
      <div className="stats">
        <Stat label="cases" value={r.total} /><Stat label="matched" value={r.matched} tone={r.matched === r.total ? "ok" : undefined} />
        <Stat label="mismatched" value={r.mismatched} tone={r.mismatched ? "bad" : undefined} />
        <Stat label="errored" value={r.errored} tone={r.errored ? "bad" : undefined} />
      </div>
      <div className="tablewrap">
        <table className="tbl" aria-label="test results">
          <thead><tr><th>Case</th><th>Origin</th><th>Verdict</th><th>Expected (COBOL) and actual (Python) output</th></tr></thead>
          <tbody>
            {r.cases.map((c) => {
              const v = VERDICT[c.verdict] ?? { label: c.verdict, tone: "warn" };
              const errs = [c.cobol, c.python].filter((x) => x && (x.status !== "ok" || x.stderr));
              return (
                <tr key={c.test_case_id} className={c.verdict === "match" ? "" : "row-bad"}>
                  <td className="num">{c.test_case_id}</td><td>{c.origin}</td>
                  <td><span className={`badge ${v.tone}`}>{v.label}</span></td>
                  <td>
                    {(c.diffs ?? []).map((d, i) => (
                      <div key={i} className="diff">
                        <div className="muted small">{d.channel}{d.line ? ` line ${d.line}` : ""}</div>
                        <pre className="exp">- {JSON.stringify(d.expected)}</pre>
                        <pre className="act">+ {JSON.stringify(d.actual)}</pre>
                      </div>
                    ))}
                    {errs.map((x) => (
                      <div key={x.execution_mode + x.test_case_id + (x === c.cobol ? "c" : "p")} className="small">
                        <b>{x === c.cobol ? "COBOL" : "Python"}</b> {x.status}{x.exit_code !== null ? ` (exit ${x.exit_code})` : ""}
                        {x.stderr && <pre className="stderr">{x.stderr}</pre>}
                      </div>
                    ))}
                    {(c.normalizations_applied?.length ?? 0) > 0 && <div className="small">normalized: {c.normalizations_applied!.join(", ")}</div>}
                    {c.cobol?.stdout !== undefined && (
                      <details><summary className="small">Output ({c.verdict === "match" ? "identical" : "COBOL"})</summary>
                        <pre className="io">{c.cobol.stdout}</pre></details>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}

export function Stat({ label, value, tone }: { label: string; value: number | string; tone?: "ok" | "bad" }) {
  return <div className={`stat ${tone ?? ""}`}><div className="v">{value}</div><div className="l">{label}</div></div>;
}
