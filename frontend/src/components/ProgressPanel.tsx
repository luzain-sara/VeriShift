import type { Run } from "../api/types";
import { parseFailure } from "../lib/evidence";
import { situation } from "../lib/runState";

/** What the pipeline is doing now, or why it stopped, in plain words. Raw failure codes stay under "Details". */
export function ProgressPanel({ run, noPipeline = false }: { run: Run; noPipeline?: boolean }) {
  const { progress, status } = run;
  const s = situation(run, noPipeline);
  const failure = parseFailure(run);
  const pct = status === "running" && progress?.total ? Math.round(((progress.completed ?? 0) / progress.total) * 100) : null;
  if (status === "completed" && !failure) return null;
  return (
    <div className={`notice ${status === "failed" ? "bad" : ""}`} aria-label="pipeline progress"
         role={status === "failed" ? "alert" : "status"} style={{ marginBottom: 16 }}>
      <b>{failure ? failure.headline : s.title}</b>
      {failure ? <div>{failure.explanation}</div> : s.explain && <div>{s.explain}</div>}
      {failure && status === "failed" && !run.python_source?.trim() && <div className="small muted">No Python candidate exists for this run.</div>}
      {s.next === "copy" && <div><a href={`#/?copy=${run.id}`}>Create a copy with test cases</a></div>}
      {s.next === "edit" && <div>To verify it, change the Python candidate below and save it.</div>}
      {pct !== null && (
        <div role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100} style={{ marginTop: 6, height: 6, background: "var(--line)", borderRadius: 3 }}>
          <div style={{ width: `${pct}%`, height: "100%", background: "var(--purple)", borderRadius: 3 }} /></div>
      )}
      {(failure?.technical ?? s.technical) && (
        <details className="small" style={{ marginTop: 4 }}><summary>Details</summary>
          <span className="mono">{failure?.technical ?? s.technical}</span></details>
      )}
      {progress?.updated_at && <div className="muted small">updated {new Date(progress.updated_at).toLocaleTimeString()}</div>}
    </div>
  );
}
