/* Derivations from what the backend returned. Nothing here infers a result the server did not state. */
import { MUTATING, counted } from "./live";
import type { BusinessRule, CaseComparison, EvidenceView, Run, SourceSegment } from "../api/types";
import { ruleMappings, mutationOf, evidenceOf } from "./evidence";
import { verificationOf, uncovered, behaved, caseStates } from "./runState";

export type Tone = "ok" | "warn" | "bad" | "dim";

export const VERDICTS: Record<CaseComparison["verdict"], { label: string; tone: Tone }> = {
  match: { label: "Match", tone: "ok" },
  mismatch: { label: "Differs", tone: "bad" },
  cobol_error: { label: "COBOL error", tone: "warn" },
  python_error: { label: "Python error", tone: "bad" },
  infra_error: { label: "Not executed", tone: "warn" },
  truncated: { label: "Output truncated", tone: "warn" },
  unavailable: { label: "Unconfirmed", tone: "warn" },
};

export const isDiffering = (c: CaseComparison) => c.verdict === "mismatch" || c.verdict === "python_error";

/** The one-line truth about a run. "ok" only for trusted, current, real-sandbox results where every case matched. */
export function status(run: Run | null, view: EvidenceView | null): { text: string; tone: Tone } {
  if (!run) return { text: "No run open", tone: "dim" };
  if (run.status === "running") {
    const stage = run.progress?.stage ?? "", done = verificationOf(run);
    // the comparison that has finished stays visible while mutants are still being scored
    if (MUTATING.includes(stage)) return { text: `${done ? `${done.matched} of ${done.total} cases match · ` : ""}mutation ${counted(run)} running`.replace("  ", " "), tone: "dim" };
    return { text: counted(run) ? `Running · ${counted(run)} compared` : "Running", tone: "dim" };
  }
  const v = verificationOf(run);
  if (!v || !v.total) return { text: run.status === "failed" ? "Failed, not verified" : "Not verified", tone: run.status === "failed" ? "bad" : "dim" };
  if (!view) return { text: "Evidence not loaded", tone: "warn" };
  if (view.stale) return { text: "Evidence stale", tone: "warn" };
  if (v.execution_mode !== "docker") return { text: "Mock results, nothing was executed", tone: "warn" };
  if (!view.trust.server_generated) return { text: "Untrusted evidence", tone: "warn" };
  if (v.mismatched) return { text: `${v.mismatched} of ${v.total} cases differ`, tone: "bad" };
  const notRun = (v.cases ?? []).filter((c) => c.verdict === "infra_error").length;
  if (notRun && notRun === v.total - v.matched) return { text: `${notRun} of ${v.total} cases not executed`, tone: "warn" };
  if (v.errored || v.matched !== v.total) return { text: `${v.total - v.matched} of ${v.total} cases unconfirmed`, tone: "warn" };
  if (uncovered(run, v).length) return { text: "Results do not cover every test case", tone: "warn" };
  if (run.status !== "completed") return { text: "Run did not finish", tone: "warn" };
  return { text: `${v.total} of ${v.total} cases match`, tone: "ok" };
}

/** What Accept would approve: the candidate and evidence revision from the evidence response on screen,
 *  only when it agrees with the run on screen. */
export function approval(run: Run | null, view: EvidenceView | null, unsaved: boolean) {
  const blocked = (why: string[]) => ({ ready: null, blockers: why });
  if (!run || !view) return blocked(["The evidence has not loaded."]);
  if (unsaved) return blocked(["You have unsaved changes to the candidate. Save or discard them first."]);
  if (!view.trust.approval_eligible)
    return blocked(view.trust.approval_blockers.length ? view.trust.approval_blockers : ["The server does not allow approval of this run."]);
  const revision = view.trust.evidence_revision, sha = view.candidate_sha256;
  if (!revision || !sha) return blocked(["The server did not state which evidence would be approved."]);
  if (run.trust?.evidence_revision !== revision) return blocked(["The run and its evidence differ. Reload before deciding."]);
  return { ready: { expected_candidate_sha256: sha, expected_evidence_revision: revision }, blockers: [] as string[] };
}

/* ---------- source locations ---------- */

export interface Location { path: string; line: number }

/** A line of the linked COBOL (what rules refer to) as a line of the file it came from. */
export function cobolLocation(map: SourceSegment[] | null | undefined, line: number, pasted = "program.cbl"): Location {
  const s = map?.find((x) => line >= x.start && line <= x.end);
  return s ? { path: s.path, line: Math.min(s.path_end, s.path_start + line - s.start) } : { path: pasted, line };
}

export interface Rule { id: string; description: string; rule: BusinessRule; cobol: number[]; python: number[] }
export const rulesOf = (run: Run | null): Rule[] =>
  ruleMappings(run?.business_rules).map((m) => ({ id: m.rule.id, description: m.rule.description ?? "", rule: m.rule, cobol: m.cobolLines, python: m.pythonLines }));

export const casesOf = (run: Run, rule: string): CaseComparison[] => {
  const linked = new Set((run.test_cases ?? []).filter((t) => t.rule_ids?.includes(rule)).map((t) => t.id));
  return (verificationOf(run)?.cases ?? []).filter((c) => linked.has(c.test_case_id));
};

export function findings(run: Run | null) {
  if (!run) return { failed: [] as CaseComparison[], notExecuted: 0, survivors: [], unsupported: [], limitations: [] as string[] };
  const ev = evidenceOf(run);
  return {
    failed: (verificationOf(run)?.cases ?? []).filter(behaved),
    // a case nobody ran is a gap, never a difference
    notExecuted: verificationOf(run) ? caseStates(run).filter((c) => c.state === "not_executed" || c.state === "skipped").length : 0,
    survivors: mutationOf(run)?.mutants.filter((m) => m.status === "survived") ?? [],
    unsupported: ev?.unsupported_constructs ?? [],
    limitations: ev?.limitations ?? [],
  };
}

export const missingFiles = (run: Run, c: CaseComparison) => {
  const wanted = run.test_cases?.find((t) => t.id === c.test_case_id)?.output_files ?? [];
  return (["cobol", "python"] as const).flatMap((side) => wanted.filter((f) => !(f in c[side].output_files)).map((f) => `${f} (${side === "cobol" ? "COBOL" : "Python"})`));
};

export const sha256 = async (text: string) =>
  [...new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text)))].map((b) => b.toString(16).padStart(2, "0")).join("");
