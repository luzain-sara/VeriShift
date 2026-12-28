import { ApiError } from "../api/client";
import { isV1, type CaseComparison, type EvidenceReport, type EvidenceView, type Run, type VerificationReport } from "../api/types";

/** A proxy in front of a stopped backend answers 502-504; without one, fetch throws a TypeError. */
export const errorText = (e: unknown) =>
  e instanceof TypeError || (e instanceof ApiError && e.status >= 502 && e.status <= 504) ? "the backend could not be reached"
    : e instanceof ApiError ? e.message || `error ${e.status}` : String(e);

/** Waiting for, or being processed by, the pipeline: the backend will change this run by itself. */
export const isActive = (r: Pick<Run, "status" | "progress"> | null) =>
  r?.status === "running" || (r?.status === "pending" && r.progress?.stage === "queued");

const STAGES: Record<string, string> = {
  queued: "Waiting to start",
  starting: "Starting",
  translating: "Translating COBOL to Python",
  translated: "Translated, not verified",
  comparing: "Comparing COBOL and Python outputs",
  mutation_testing: "Testing how strong the test cases are",
  generating_tests: "Generating extra test cases",
  reverifying: "Verifying again with the extra test cases",
  rescoring_mutations: "Re-checking test strength",
  awaiting_review: "Ready for human review",
  incomplete: "Stopped before finishing",
};
/** The API does not restrict stage names, so unknown ones are shown as plain words. */
export const stageLabel = (stage: string) => {
  const words = stage.replace(/_/g, " ");
  return STAGES[stage] ?? words.charAt(0).toUpperCase() + words.slice(1);
};

type Reports = { evidence: unknown; verification: unknown };
export function verificationOf(r: Reports): VerificationReport | null {
  const ev = isV1<EvidenceReport>(r.evidence) ? r.evidence : null;
  return ev?.verification ?? (isV1<VerificationReport>(r.verification) ? r.verification : null);
}

/** Test cases the stored results do not include, e.g. ones added after they were produced. */
export function uncovered(run: Pick<Run, "test_cases">, v: VerificationReport | null): string[] {
  if (!v?.cases?.length) return [];
  const done = new Set(v.cases.map((c) => c.test_case_id));
  return (run.test_cases ?? []).map((t) => t.id).filter((id) => !done.has(id));
}

const cases = (n: number) => `${n} test case${n === 1 ? "" : "s"}`;

/* ---------- what happened to each test case ---------- */

export type CaseState = "passed" | "mismatch" | "error" | "not_executed" | "pending" | "skipped";
export const STATE_LABELS: Record<CaseState, string> = {
  passed: "Passed", mismatch: "Behavioural mismatch", error: "Execution error",
  not_executed: "Not executed", pending: "Pending", skipped: "Skipped",
};

/** A program that was never run is not a failure: only "mismatch" and "error" are things that happened. */
export function caseState(verdict: CaseComparison["verdict"]): CaseState {
  if (verdict === "match") return "passed";
  if (verdict === "mismatch") return "mismatch";
  return verdict === "infra_error" ? "not_executed" : "error";
}
export const behaved = (c: CaseComparison) => ["mismatch", "error"].includes(caseState(c.verdict));

/** Every configured or reported case. One without a result is pending while it can still arrive, skipped when the
 *  report left it out, and not executed when the run ended without any report. */
export function caseStates(run: Run): { id: string; state: CaseState; item?: CaseComparison }[] {
  const reported = verificationOf(run)?.cases ?? [];
  const done = new Set(reported.map((c) => c.test_case_id));
  const absent: CaseState = isActive(run) ? "pending" : reported.length ? "skipped" : run.status === "pending" ? "pending" : "not_executed";
  return [
    ...reported.map((item) => ({ id: item.test_case_id, state: caseState(item.verdict), item })),
    ...(run.test_cases ?? []).filter((t) => !done.has(t.id)).map((t) => ({ id: t.id, state: absent })),
  ];
}

/** "15 of 17 passed · 2 not executed" */
export function describeStates(states: { state: CaseState }[]): string {
  const n = (k: CaseState) => states.filter((s) => s.state === k).length;
  const rest = (Object.keys(STATE_LABELS) as CaseState[]).filter((k) => k !== "passed" && n(k)).map((k) => `${n(k)} ${STATE_LABELS[k].toLowerCase()}`);
  return [`${n("passed")} of ${states.length} passed`, ...rest].join(" · ");
}

export interface Outcome { tone: "ok" | "warn" | "bad" | "neutral"; title: string; detail?: string }

/** What the stored results say. "ok" only when every case matched in a real, current, completed run. */
export function outcome(run: Run, stale: boolean): Outcome {
  if (run.status === "running") return { tone: "neutral", title: "Verification in progress" };
  if (run.status === "pending") return { tone: "neutral", title: "Not verified yet" };
  const v = verificationOf(run);
  if (!v || v.total === 0)
    return run.status === "failed" ? { tone: "bad", title: "Failed, not verified" }
      : { tone: "warn", title: "Not verified", detail: "The run finished without comparing any outputs." };
  if (stale) return { tone: "warn", title: "Results are out of date", detail: "They belong to a different Python candidate." };
  const missing = uncovered(run, v);
  if (missing.length) return { tone: "warn", title: "Results do not cover every test case",
    detail: `Not verified yet: ${missing.join(", ")}. The results below are for the earlier test cases only.` };
  const mock = v.execution_mode === "mock" ? "Mock results: no real program was executed. " : "";
  if (v.matched !== v.total || v.mismatched || v.errored) {
    const notRun = (v.cases ?? []).filter((c) => c.verdict === "infra_error").length, errored = v.errored - notRun;
    const parts = [v.mismatched && `${v.mismatched} of ${cases(v.total)} differ${v.mismatched === 1 ? "s" : ""}`,
                   errored > 0 && `${errored} of ${cases(v.total)} could not be compared`,
                   notRun && `${notRun} of ${cases(v.total)} ${notRun === 1 ? "was" : "were"} not executed`].filter(Boolean);
    return { tone: notRun && !v.mismatched && errored <= 0 ? "warn" : "bad", title: parts.join(", ") || `Only ${v.matched} of ${cases(v.total)} match`,
             detail: `${mock}See the verification tab for details.` };
  }
  if (run.status === "failed")
    return { tone: "warn", title: `Run failed after ${cases(v.total)} matched`, detail: `${mock}Later checks did not finish.` };
  const title = `All executed tests matched (${v.total === 1 ? "the only test case" : `all ${cases(v.total)}`})`;
  return { tone: mock ? "warn" : "ok", title, detail: `${mock}This does not prove the programs are equivalent; a human must review it.` };
}

/** Why Accept is unavailable, or null when it looks allowed. It mirrors the server, which accepts an approve only for a
 *  completed run whose evidence is ready for review, and refuses anything else with 409 (shown as an error). */
export function acceptBlocked(run: Run, view: EvidenceView | null, unsaved: boolean): string | null {
  if (run.status === "running") return "the run is still in progress.";
  if (!view) return "the evidence has not loaded.";
  if (!run.python_source?.trim()) return "there is no Python candidate yet.";
  if (unsaved) return "you have unsaved changes to the candidate. Save or undo them first.";
  if (view.stale) return "the evidence is for a different candidate. Verify the current one first.";
  if (run.status === "failed") return "the run failed, so its evidence is incomplete.";
  const v = verificationOf(view);
  if (run.status !== "completed" || !v || v.total === 0) return "this candidate has not been verified.";
  if (v.candidate_sha256 !== view.candidate_sha256) return "the evidence is for a different candidate. Verify the current one first.";
  const missing = uncovered(run, v);
  if (missing.length) return `the results do not cover these test cases: ${missing.join(", ")}. Wait for them to be verified.`;
  return null;
}

export interface Situation { title: string; explain: string; next: "copy" | "edit" | null; technical?: string }

const ERRORS: Record<string, string> = {
  BudgetExceeded: "It reached one of its limits for time, program executions or Gemini requests.",
  IntelligenceError: "Gemini did not return a usable answer.",
};

/** No Python, and nothing is working on it: translation can be asked for. */
export const needsTranslation = (run: Run) =>
  !run.python_source?.trim() && (run.status === "failed" || (run.status === "pending" && run.progress?.stage !== "queued"));

/** How to give the backend a translator. */
export const SETUP = "restart the backend with tools/start.ps1, which loads GEMINI_MODEL and GEMINI_API_KEY";

/** Explains where a run is, in plain words, and what the user can do next. */
export function situation(run: Run): Situation {
  const p = run.progress, hasCases = !!run.test_cases?.length, hasPython = !!run.python_source?.trim();
  const retry = hasPython && hasCases ? "edit" : "copy";
  if (run.status === "running")
    return { title: p ? stageLabel(p.stage) : "Running", explain: p?.message ?? "", next: null };
  if (run.status === "failed") {
    const failed = hasPython ? "Run failed" : "Translation failed";
    const message = p?.message ?? "", error = /^Pipeline stopped \((\w+)(?:: (\w+))?\)/.exec(message);
    if (message.includes("pipeline is not configured") || error?.[2] === "configuration")
      return { title: "Gemini is not configured", next: retry, technical: message,
        explain: `Nothing was translated. To fix it, ${SETUP}.` };
    const during = p && p.stage !== "incomplete" ? ` while: ${stageLabel(p.stage)}` : "";
    if (error) return { title: `${failed}${during}`, next: retry, technical: message,
      explain: ERRORS[error[1]] ?? "Something unexpected stopped the pipeline." };
    if (p?.stage === "incomplete") {
      const infra = verificationOf(run)?.cases.some((c) => c.verdict === "infra_error");
      return { title: failed, next: retry, explain: infra
        ? "The sandbox could not run some programs. Check that Docker is running on the backend."
        : "Some checks did not finish. The verification and evidence tabs show what is available." };
    }
    return { title: failed, explain: message || "No reason was recorded.", next: retry };
  }
  if (run.status === "completed")
    return p ? { title: stageLabel(p.stage), explain: "", next: null }
      : { title: "Finished", explain: "No pipeline progress was recorded for this run.", next: null };
  if (p?.stage === "queued") return { title: hasPython ? "Waiting for verification" : "Waiting for translation", next: null,
    explain: hasPython ? "It starts by itself when the worker is free."
      : `It starts by itself when the worker is free. If this does not change, the backend has no translator: ${SETUP}. Restarting translates waiting runs.` };
  if (p) return { title: stageLabel(p.stage), explain: p.message, next: null };
  if (!hasCases && hasPython) return { title: "Verification not started", explain: "Add test cases, then run verification.", next: retry };
  if (!hasCases) return { title: "Not started", explain: "This run has no test cases, so there is nothing to verify.", next: "copy" };
  if (hasPython) return { title: "Verification not started", explain: "The Python candidate has not been run. Use Run Verification.", next: retry };
  return { title: "Translation not started", next: retry,
    explain: `The backend did not queue this run, so there is no Python yet. The usual cause is that Gemini was not configured. Choose Start translation.` };
}
