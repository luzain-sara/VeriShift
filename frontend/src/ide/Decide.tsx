import { useState } from "react";
import { Check, Download, Pencil, X } from "lucide-react";
import { api } from "../api/client";
import { useStore } from "../state/store";
import { approval, findings } from "../lib/view";
import { decisionLabel } from "../lib/evidence";
import { go } from "../nav";
import { Provenance } from "./SidePanel";

export function download(name: string, text: string) {
  const url = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
  Object.assign(document.createElement("a"), { href: url, download: name }).click();
  URL.revokeObjectURL(url);
}

export function Decide() {
  const s = useStore();
  const [comment, setComment] = useState("");
  const run = s.run!;
  const { ready, blockers } = approval(run, s.view, s.unsaved);
  const decision = s.session!.decision;
  const f = findings(run);
  const name = s.reviewer.trim();
  const off = !!s.busy || run.status === "running" || !name;
  return (
    <div className="decide">
      <h3>Decision on candidate {run.candidate_version ? `v${run.candidate_version}` : ""}</h3>
      <Provenance />
      <dl>
        <div><dt>Evidence</dt><dd className={ready ? "" : "tone-warn"}>{s.view?.stale ? "Stale" : run.verification ? "Matches this candidate" : "Not verified"}</dd></div>
        <div><dt>Differences</dt><dd className={f.failed.length ? "tone-bad" : ""}>{!run.verification ? "not verified" : f.notExecuted ? `${f.failed.length}, ${f.notExecuted} not executed` : f.failed.length}</dd></div>
        <div><dt>Surviving mutants</dt><dd className={f.survivors.length ? "tone-warn" : ""}>{run.mutation ? f.survivors.length : "not run"}</dd></div>
        <div><dt>Status</dt><dd role="status" aria-label="Review status">{decision !== "approve" ? (decision ? decisionLabel(decision) : "Awaiting review")
          : s.view?.acceptance?.verified_acceptance && !s.unsaved ? "Verified and approved" : "Accepted, verification not confirmed"}</dd></div>
      </dl>
      {blockers.length > 0 && <div role="status"><p className="note">Accept is unavailable:</p><ul className="plain">{blockers.map((b) => <li key={b} className="tone-warn">{b}</li>)}</ul></div>}
      <div className="live-form">
        <label>Your name<input value={s.reviewer} maxLength={100} onChange={(e) => s.setReviewer(e.target.value)} /></label>
        <label>Comment<textarea value={comment} maxLength={5000} onChange={(e) => setComment(e.target.value)} /></label>
      </div>
      <div className="row">
        <button className="btn small accept" disabled={off || !ready || decision === "approve"} onClick={() => void s.actions.decide("approve", comment, ready)}><Check size={13} />Accept</button>
        <button className="btn small ghost" onClick={() => { s.set({ mode: "compare" }); go(`/workspace?run=${run.id}`); }}><Pencil size={12} />Edit</button>
        <button className="btn small ghost" disabled={off} onClick={() => void s.actions.decide("reject", comment, null)}><X size={13} />Reject</button>
      </div>
      {!name && <p className="note">Enter your name to record a decision.</p>}
      <h3>Export</h3>
      <div className="row">
        <button className="btn small ghost" disabled={decision !== "approve" || s.unsaved} onClick={() => download(`run_${run.id}_candidate.py`, run.python_source!)}><Download size={12} />Accepted code</button>
        <a className="btn small ghost" href={api.exportUrl(run.id)} download={`verishift-run-${run.id}.json`}><Download size={12} />Evidence report</a>
      </div>
    </div>
  );
}
