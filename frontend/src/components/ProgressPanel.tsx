import type { Progress, RunStatus } from "../api/types";

export function ProgressPanel({ status, progress }: { status: RunStatus; progress: Progress | null }) {
  if (!progress) return <p className="muted">No pipeline progress reported yet.</p>;
  const pct = progress.total ? Math.round(((progress.completed ?? 0) / progress.total) * 100) : null;
  return (
    <div className="progress" aria-label="pipeline progress">
      <div><strong>{progress.stage}</strong> · {status}{progress.message ? ` — ${progress.message}` : ""}</div>
      {pct !== null && (
        <div className="bar"><div style={{ width: `${pct}%` }} />
          <span>{progress.completed}/{progress.total}</span></div>
      )}
      {progress.updated_at && <div className="muted small">updated {new Date(progress.updated_at).toLocaleTimeString()}</div>}
    </div>
  );
}
