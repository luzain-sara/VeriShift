import { isV1, type EvidenceReport, type EvidenceView } from "../api/types";
import { ModeBadge } from "./Badges";

export function EvidencePanel({ view }: { view: EvidenceView | null }) {
  if (!view) return <p className="muted">Loading evidence…</p>;
  const ev = isV1<EvidenceReport>(view.evidence) ? view.evidence : null;
  return (
    <section aria-label="evidence">
      <h3>Evidence {view.execution_modes.map((m) => <ModeBadge key={m} mode={m} />)}</h3>
      {view.stale && (
        <div role="alert" className="error">STALE: {view.stale_reasons.join("; ")}. Reverification is required.</div>
      )}
      {!view.evidence && <p className="muted">No evidence report stored for this run.</p>}
      {ev && (
        <>
          {ev.unsupported_constructs.length > 0 && (
            <><h4>Unsupported COBOL constructs (flagged)</h4>
              <ul>{ev.unsupported_constructs.map((u, i) => <li key={i}>{u.construct}{u.line ? ` (line ${u.line})` : ""} {u.note}</li>)}</ul></>
          )}
          {ev.repairs.length > 0 && (
            <><h4>Repair attempts</h4>
              <ul>{ev.repairs.map((r) => <li key={r.iteration}>#{r.iteration}: {r.reason} — {r.matched}/{r.total} matched</li>)}</ul></>
          )}
          {ev.limitations.length > 0 && (
            <><h4>Limitations</h4><ul>{ev.limitations.map((l, i) => <li key={i}>{l}</li>)}</ul></>
          )}
          <p className="note">The evidence never contains a final decision. Only a human reviewer approves or rejects.</p>
        </>
      )}
      {view.evidence && !ev && <pre>{JSON.stringify(view.evidence, null, 2)}</pre>}
    </section>
  );
}
