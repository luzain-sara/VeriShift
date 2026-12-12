import type { Run } from "../api/types";
import { situation } from "../lib/runState";

export function ProgressPanel({ run, noPipeline = false }: { run: Run; noPipeline?: boolean }) {
  const { progress, status } = run;
  const s = situation(run, noPipeline);
  const pct = status === "running" && progress?.total ? Math.round(((progress.completed ?? 0) / progress.total) * 100) : null;
  return (
    <div className={status === "failed" ? "progress failure" : "progress"} aria-label="pipeline progress"
         role={status === "failed" ? "alert" : undefined}>
      <div><strong>{s.title}</strong></div>
      {s.explain && <div>{s.explain}</div>}
      {s.next === "copy" && <div><a href={`#/?copy=${run.id}`}>Create a copy with test cases</a></div>}
      {s.next === "edit" && <div>To verify it, change the Python candidate below and save it.</div>}
      {pct !== null && (
        <div className="bar"><div style={{ width: `${pct}%` }} />
          <span>{progress!.completed ?? 0}/{progress!.total}</span></div>
      )}
      {s.technical && <div className="muted small">Details: {s.technical}</div>}
      {progress?.updated_at && <div className="muted small">updated {new Date(progress.updated_at).toLocaleTimeString()}</div>}
    </div>
  );
}
