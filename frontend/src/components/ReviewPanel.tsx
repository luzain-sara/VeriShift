import { useState } from "react";
import { AlertTriangle, Check, CheckCircle2, Info, Pencil, ShieldCheck, X, XCircle } from "lucide-react";
import type { Review, ReviewDecision } from "../api/types";
import { currentDecision, decisionLabel, type Finding } from "../lib/evidence";
import { errorText, type Outcome } from "../lib/runState";
import { ModeBadge } from "./Badges";

export interface ReviewPanelProps {
  reviews: Review[];
  onDecision: (decision: ReviewDecision, reviewer: string, comment: string) => Promise<void>;
  onEdit: () => void;
  /** When set, Accept is disabled and this reason is shown (the server also refuses with 409). */
  acceptBlockedReason?: string | null;
  /** The evidence came from mock execution: say so on the button and beside it. */
  mock?: boolean;
  /** Run is in progress or has no candidate: nothing can be decided or edited yet. */
  busyReason?: string | null;
  /** Edit is impossible (e.g. no candidate exists to edit). */
  editBlockedReason?: string | null;
  outcome?: Outcome | null;
  findings?: Finding[];
  limitations?: string[];
  unresolved?: string[];
}

const TONE = { ok: CheckCircle2, warn: AlertTriangle, bad: XCircle };

/** Accept / Edit / Reject. Accept -> "approve", Reject -> "reject"; Edit returns to the workspace with the editor enabled
 *  (saving records a "needs_changes" review and clears stale evidence on the server). Nothing here approves by itself. */
export function ReviewPanel({
  reviews, onDecision, onEdit, acceptBlockedReason, mock = false, busyReason = null, editBlockedReason = null, outcome, findings = [], limitations = [], unresolved = [],
}: ReviewPanelProps) {
  const [reviewer, setReviewer] = useState("");
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const current = currentDecision(reviews);

  async function decide(d: ReviewDecision) {
    if (!reviewer.trim()) { setError("Enter reviewer name"); return; }
    if (d === "reject" && !comment.trim()) { setError("A rejection needs a comment"); return; }
    setBusy(true); setError(null); setDone(null);
    try { await onDecision(d, reviewer.trim(), comment); setComment(""); setDone(d === "approve" ? "Approval recorded." : "Rejection recorded."); }
    catch (e) { setError(`The decision was not saved: ${errorText(e)}`); }
    finally { setBusy(false); }
  }

  const acceptOff = busy || !!busyReason || !!acceptBlockedReason || current?.decision === "approve";
  const rejectOff = busy || !!busyReason || current?.decision === "reject";
  return (
    <aside className="review-panel" aria-label="human review">
      <div>
        <h2><ShieldCheck size={22} color="var(--purple)" aria-hidden="true" />Review &amp; Decision</h2>
        <p className="muted small">Assess the modernization results and record your decision. Nothing is approved automatically.</p>
      </div>

      <div className="review-scroll">
      {outcome && (
        <div>
          <h3>Outcome Summary</h3>
          <div className={`outcome-box ${outcome.tone === "neutral" ? "" : outcome.tone}`}>
            <b>{outcome.tone === "ok" ? <CheckCircle2 size={18} color="var(--ok)" aria-hidden="true" /> : <Info size={18} aria-hidden="true" />}{outcome.title}</b>
            {outcome.detail && <div className="small">{outcome.detail}</div>}
          </div>
        </div>
      )}
      <p className="small muted" role="note"><Info size={13} aria-hidden="true" style={{ verticalAlign: -2 }} /> Passing tests do not establish complete behavioural equivalence.</p>

      {findings.length > 0 && (
        <div>
          <h3>Key Findings</h3>
          <ul className="findings">
            {findings.map((f) => { const I = TONE[f.tone]; return <li key={f.text} className={f.tone}><I size={15} aria-hidden="true" /><span>{f.text}</span></li>; })}
          </ul>
        </div>
      )}

      {(unresolved.length > 0 || limitations.length > 0) && (
        <div>
          <h3>Unresolved before you decide</h3>
          <ul className="findings">
            {unresolved.map((t) => <li key={t} className="warn"><AlertTriangle size={15} aria-hidden="true" /><span>{t}</span></li>)}
          </ul>
          {limitations.length > 0 && (
            <details className="small"><summary>Recorded limitations ({limitations.length})</summary>
              <ul>{limitations.map((l, i) => <li key={i}>{l}</li>)}</ul></details>
          )}
        </div>
      )}

      <div>
        <h3>Review history</h3>
        {reviews.length === 0 ? <p className="muted small">No reviews yet.</p> : (
          <ul className="history">
            {[...reviews].reverse().map((r) => (
              <li key={r.id}><b>{decisionLabel(r.decision)}</b> by {r.reviewer}{r.target && !r.target.startsWith("system:") ? ` on ${r.target}` : ""}
                {r.comment ? ` — ${r.comment}` : ""} <span className="muted small">{new Date(r.created_at).toLocaleString()}</span></li>
            ))}
          </ul>
        )}
      </div>
      </div>

      <div className="review-decide">
      <div>
        <h3>Your Decision</h3>
        {current && <p className="small" role="status" style={{ marginBottom: 8 }}>Current decision: <b>{decisionLabel(current.decision)}</b> by {current.reviewer}.</p>}
        <div className="field" style={{ gap: 8 }}>
          <input aria-label="reviewer" placeholder="Reviewer name" maxLength={100} value={reviewer} onChange={(e) => setReviewer(e.target.value)} />
          <textarea aria-label="comment" rows={3} placeholder="Add review comments (required to reject)" value={comment} onChange={(e) => setComment(e.target.value)} />
        </div>
        <div className="decision-row" style={{ marginTop: 10 }}>
          <button type="button" className="btn accept" disabled={acceptOff} title={acceptBlockedReason ?? busyReason ?? undefined}
                  onClick={() => decide("approve")}><Check size={15} aria-hidden="true" />{mock ? "Accept mock result" : "Accept"}</button>
          <button type="button" className="btn edit" disabled={busy || !!busyReason || !!editBlockedReason} title={busyReason ?? editBlockedReason ?? undefined} onClick={onEdit}><Pencil size={15} aria-hidden="true" />Edit</button>
          <button type="button" className="btn reject" disabled={rejectOff} title={busyReason ?? undefined} onClick={() => decide("reject")}><X size={15} aria-hidden="true" />Reject</button>
        </div>
        {mock && <p style={{ marginTop: 8 }}><ModeBadge mode="mock" /></p>}
        {busyReason && <p className="muted small" style={{ marginTop: 8 }}>Decisions unavailable: {busyReason}</p>}
        {!busyReason && acceptBlockedReason && <p className="muted small" style={{ marginTop: 8 }}>Accept unavailable: {acceptBlockedReason}</p>}
        {error && <p role="alert" className="error small" style={{ marginTop: 8 }}>{error}</p>}
        {done && <p role="status" className="small" style={{ marginTop: 8, color: "var(--ok)" }}>{done}</p>}
      </div>

      </div>
    </aside>
  );
}
