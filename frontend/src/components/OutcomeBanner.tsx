import type { Run } from "../api/types";
import { outcome, verificationOf } from "../lib/runState";

export function OutcomeBanner({ run, stale }: { run: Run; stale: boolean }) {
  const o = outcome(run, stale);
  return (
    <div className={`notice ${o.tone === "neutral" ? "" : o.tone}`} aria-label="verification outcome" style={{ marginBottom: 16 }}>
      <b>{o.title}</b>{o.detail && <div className="small">{o.detail}</div>}
    </div>
  );
}

/** Compact form for the runs list, which cannot check for stale results: a match is never shown green here. */
export function OutcomeText({ run }: { run: Run }) {
  const o = outcome(run, false);
  const mock = run.status === "completed" && verificationOf(run)?.execution_mode === "mock";
  return <span className={`badge ${o.tone === "ok" || o.tone === "neutral" ? "" : o.tone}`}>{mock ? "MOCK: " : ""}{o.title}</span>;
}
