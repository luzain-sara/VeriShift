import { Languages } from "lucide-react";
import { useStore } from "../state/store";
import { needsTranslation, SETUP } from "../lib/runState";

/** Queues translation of this same run; no new run is created and its tests are not touched. */
export function StartTranslation() {
  const s = useStore();
  if (!s.run || !needsTranslation(s.run)) return null;
  const missing = s.health?.translation?.available === false;
  const label = s.run.status === "failed" ? "Retry translation" : "Start translation";
  return (
    <>
      <button className="action" data-next={!s.busy && !missing} disabled={!!s.busy || s.offline || missing} onClick={s.actions.translate}>
        <i aria-hidden="true"><Languages size={15} /></i>
        <span><b>{label}</b><small>Sends the COBOL of this run to Gemini{s.health?.translation?.model ? ` (${s.health.translation.model})` : ""}.</small></span>
      </button>
      {missing && <p className="note tone-bad" role="alert">The backend has no translator: {SETUP}.</p>}
    </>
  );
}
