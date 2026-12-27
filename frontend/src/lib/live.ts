/* What the running job has reported so far, read from the progress the backend already sends. */
import type { Run } from "../api/types";

export const COMPARING = ["queued", "starting", "comparing", "reverifying"];
export const MUTATING = ["mutation_testing", "generating_tests", "rescoring_mutations"];
export const stageOf = (run: Run) => (run.status === "running" || run.status === "pending" ? run.progress?.stage ?? "" : "");

/** "T1: match; T2: mismatch" as [case, verdict] pairs. Other messages give none. */
export const reported = (message: string | undefined) => (message ?? "").split("; ").flatMap((item) => {
  const at = item.lastIndexOf(": ");
  const verdict = item.slice(at + 2);
  return at > 0 && /^(match|mismatch|cobol_error|python_error|infra_error|truncated|unavailable)$/.test(verdict) ? [[item.slice(0, at), verdict] as const] : [];
});

/** "3/6" for the stage in hand, when the backend has counted it. */
export const counted = (run: Run) => (run.progress?.total ? `${run.progress.completed ?? 0}/${run.progress.total}` : "");
