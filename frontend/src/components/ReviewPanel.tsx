import { useState } from "react";
import type { Review, ReviewDecision } from "../api/types";

interface Props {
  reviews: Review[];
  onDecision: (decision: ReviewDecision, reviewer: string, comment: string) => Promise<void>;
  onEdit: () => void;
  disabled?: boolean;
  /** When set, Accept is disabled and this reason is shown (the server also refuses with 409). */
  acceptBlockedReason?: string | null;
}

/** Accept / Edit / Reject. Accept -> "approve", Reject -> "reject"; Edit opens the candidate editor
 *  (saving records a "needs_changes" review and clears stale evidence on the server). */
export function ReviewPanel({ reviews, onDecision, onEdit, disabled, acceptBlockedReason }: Props) {
  const [reviewer, setReviewer] = useState("");
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function decide(d: ReviewDecision) {
    if (!reviewer.trim()) { setError("Enter reviewer name"); return; }
    if (d === "reject" && !comment.trim()) { setError("A rejection needs a comment"); return; }
    setBusy(true); setError(null);
    try { await onDecision(d, reviewer.trim(), comment); setComment(""); }
    catch (e) { setError(String(e)); }
    finally { setBusy(false); }
  }

  return (
    <section aria-label="human review">
      <h3>Human review</h3>
      <div className="row">
        <input aria-label="reviewer" placeholder="reviewer" value={reviewer} onChange={(e) => setReviewer(e.target.value)} />
        <input aria-label="comment" placeholder="comment" value={comment} onChange={(e) => setComment(e.target.value)} className="grow" />
      </div>
      <div className="row">
        <button className="accept" disabled={busy || disabled || !!acceptBlockedReason} title={acceptBlockedReason ?? undefined}
                onClick={() => decide("approve")}>Accept</button>
        <button disabled={busy || disabled} onClick={onEdit}>Edit</button>
        <button className="reject" disabled={busy || disabled} onClick={() => decide("reject")}>Reject</button>
      </div>
      {acceptBlockedReason && <p className="muted small">Accept unavailable: {acceptBlockedReason}</p>}
      {error && <p role="alert" className="error">{error}</p>}
      <h4>History</h4>
      {reviews.length === 0 ? <p className="muted">No reviews yet.</p> : (
        <ul className="reviews">
          {reviews.map((r) => (
            <li key={r.id}><strong>{r.decision}</strong> by {r.reviewer}
              {r.target ? ` on ${r.target}` : ""} — {r.comment} <span className="muted small">{new Date(r.created_at).toLocaleString()}</span></li>
          ))}
        </ul>
      )}
    </section>
  );
}
