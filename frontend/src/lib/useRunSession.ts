import { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import type { EvidenceView, Review, Run } from "../api/types";
import { errorText, isActive } from "./runState";

export const POLL_MS = 1500;

/** Loads a run with its reviews and evidence, and keeps it fresh while the pipeline is working on it. */
export function useRunSession(runId: number | null) {
  const [run, setRun] = useState<Run | null>(null);
  const [reviews, setReviews] = useState<Review[]>([]);
  const [evidence, setEvidence] = useState<EvidenceView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [noPipeline, setNoPipeline] = useState(false); // the backend said nobody will verify the last edit

  const load = useCallback(async () => {
    if (runId === null) return;
    try {
      const [r, rv, ev] = await Promise.all([api.getRun(runId), api.listReviews(runId), api.evidence(runId)]);
      setRun(r); setReviews(rv); setEvidence(ev); setError(null);
    } catch (e) { setError(errorText(e)); }
  }, [runId]);

  useEffect(() => { setRun(null); setReviews([]); setEvidence(null); setError(null); load(); }, [load]);

  // Poll lightweight progress while the run is queued or running; reload everything when it stops.
  const active = run?.status === "running" || (isActive(run) && !noPipeline);
  useEffect(() => {
    if (!active || runId === null) return;
    const t = setInterval(async () => {
      try {
        const p = await api.progress(runId);
        if (!isActive(p)) load();
        else setRun((r) => (r ? { ...r, status: p.status, progress: p.progress } : r));
      } catch { /* transient; next tick retries */ }
    }, POLL_MS);
    return () => clearInterval(t);
  }, [active, runId, load]);

  return { run, setRun, reviews, setReviews, evidence, error, noPipeline, setNoPipeline, active, reload: load };
}
export type RunSession = ReturnType<typeof useRunSession>;
