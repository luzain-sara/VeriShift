import { Fragment } from "react";
import { ArrowUpRight } from "lucide-react";
import type { EvidenceView, Run } from "../api/types";
import { evidenceOf, gapRows, mutationOf, verificationOf } from "../lib/evidence";
import { ModeBadge } from "./Badges";

/** Surviving mutants: what the existing tests did not detect, and why no test was generated, if none was. */
export function GapsPanel({ run }: { run: Run }) {
  const mut = mutationOf(run);
  if (!mut) {
    const waiting = run.status === "running" || run.status === "pending";
    return <div className="empty"><b>{waiting ? "Mutation analysis has not run yet" : "Mutation analysis was not evaluated"}</b>
      Verification gaps are found by mutating the candidate, which only happens after all outputs match.</div>;
  }
  const rows = gapRows(run);
  if (rows.length === 0)
    return <div className="empty"><b>No surviving mutants</b>Every mutant in this analysis was detected by the test suite ({mut.killed} of {mut.total} killed).
      This does not prove the candidate is equivalent.</div>;
  return (
    <div aria-label="verification gaps">
      <p className="muted small" style={{ marginBottom: 8 }}>{rows.length} surviving mutant{rows.length === 1 ? "" : "s"}. Each is a verification gap, not proof that the candidate is defective.</p>
      {rows.map(({ mutant: m, tests, reason }) => (
        <div key={m.id} className="gap gap-card">
          <div>
            <span className="pill">{m.rule_ids.length ? `RULE ${m.rule_ids.join(", ")}` : "NO RULE ASSOCIATION"}</span>
            <h3>{m.operator.replace(/_/g, " ")} at line {m.line}</h3>
            <p>Changing <code>{m.description}</code> did not change any test result.</p>
            {tests.length > 0 ? (
              <dl className="kv" style={{ marginTop: 8 }}>
                {tests.map((t) => (<Fragment key={t.id}><dt>Generated test</dt><dd>{t.id}: <code>{JSON.stringify(t.case.stdin)}</code>
                  {t.accepted ? " (accepted)" : " (not accepted)"}</dd></Fragment>))}
              </dl>
            ) : (
              <p className="small" style={{ marginTop: 8 }}><b>No test generated.</b> {reason ?? "No generated test targets this mutant."}</p>
            )}
          </div>
          <div>
            <div className="field-label" style={{ marginBottom: 4 }}>Related evidence</div>
            <dl className="kv">
              <dt>Mutant</dt><dd className="mono">{m.id}</dd>
              <dt>Location</dt><dd>line {m.line}{m.col ? `, col ${m.col}` : ""}</dd>
              <dt>Mutant source</dt><dd className="mono">{m.source_sha256.slice(0, 12)}…</dd>
              <dt>Killed by</dt><dd>{m.killed_by.length ? m.killed_by.join(", ") : "no test"}</dd>
            </dl>
          </div>
        </div>
      ))}
    </div>
  );
}

/** Evidence summary with provenance: which execution produced it and which sources it is bound to. */
export function EvidenceSummary({ run, view, onInspect }: { run: Run; view: EvidenceView | null; onInspect: () => void }) {
  const ev = evidenceOf(run), v = verificationOf(run), mut = mutationOf(run);
  if (!ev && !v) return <div className="empty"><b>No evidence yet</b>The evidence report is stored after the pipeline has finished.</div>;
  const short = (h?: string | null) => (h ? `${h.slice(0, 12)}…${h.slice(-4)}` : "—");
  return (
    <div className="gap">
      <dl className="kv" aria-label="evidence summary">
        <dt>Execution</dt><dd><ModeBadge mode={ev?.execution_mode ?? v?.execution_mode} /></dd>
        <dt>Verification</dt><dd>{v ? `${v.matched} of ${v.total} cases matched` : "not available"}</dd>
        <dt>Mutation</dt><dd>{mut ? `${mut.killed} of ${mut.total} mutants killed` : "not evaluated"}</dd>
        <dt>Generated tests</dt><dd>{ev ? ev.generated_tests.length : "—"}</dd>
        <dt>Limitations</dt><dd>{ev ? `${ev.limitations.length} recorded` : "—"}</dd>
        <dt>Freshness</dt><dd>{view?.stale ? <span className="badge bad">stale</span> : "current"}</dd>
      </dl>
      <div>
        <dl className="kv">
          <dt>COBOL source</dt><dd className="mono" title={v?.cobol_sha256}>{short(v?.cobol_sha256)}</dd>
          <dt>Candidate</dt><dd className="mono" title={view?.candidate_sha256 ?? undefined}>{short(view?.candidate_sha256 ?? ev?.candidate_sha256)}</dd>
          <dt>Suite</dt><dd>{run.test_cases?.length ?? 0} cases</dd>
        </dl>
        <p style={{ marginTop: 14 }}><button type="button" className="btn dark" onClick={onInspect}>Inspect Evidence <ArrowUpRight size={15} aria-hidden="true" /></button></p>
      </div>
    </div>
  );
}
