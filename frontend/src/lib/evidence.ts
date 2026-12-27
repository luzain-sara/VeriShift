import {
  isV1, type BusinessRule, type EvidenceReport, type EvidenceView, type MutationReport, type Review, type Run,
  type VerificationReport,
} from "../api/types";
import { verificationOf } from "./runState";

/* ---------- business rules and their source mappings ---------- */

/** Pipeline rules list individual lines; the hand-written format is an inclusive [start, end] range. */
export function lineSet(lines: unknown, rule: BusinessRule): number[] {
  const l = Array.isArray(lines) ? lines.filter((n): n is number => Number.isInteger(n) && n > 0) : [];
  if (l.length === 2 && !("condition" in rule)) {
    const out: number[] = [];
    for (let n = l[0]; n <= l[1]; n++) out.push(n);
    return out;
  }
  return [...new Set(l)].sort((a, b) => a - b);
}

export interface RuleMapping { rule: BusinessRule; cobolLines: number[]; pythonLines: number[]; mapped: boolean }

/** A rule is "mapped" only when the backend supplied Python lines for it. Nothing is inferred here. */
export function ruleMappings(rules: BusinessRule[] | null | undefined): RuleMapping[] {
  return (rules ?? []).map((rule) => {
    const pythonLines = lineSet(rule.python_lines, rule);
    return { rule, cobolLines: lineSet(rule.cobol_lines, rule), pythonLines, mapped: pythonLines.length > 0 };
  });
}

export function mappingCoverage(rules: BusinessRule[] | null | undefined): { mapped: number; total: number } {
  const m = ruleMappings(rules);
  return { mapped: m.filter((x) => x.mapped).length, total: m.length };
}

/** Compact "48, 60, 62, 78" -> "48, 60, 62, 78"; consecutive lines collapse into ranges. */
export function formatLines(lines: number[]): string {
  const groups: [number, number][] = [];
  for (const n of lines) {
    const last = groups[groups.length - 1];
    if (last && n === last[1] + 1) last[1] = n; else groups.push([n, n]);
  }
  return groups.map(([a, b]) => (a === b ? `${a}` : `${a}–${b}`)).join(", ");
}

/* ---------- evidence accessors ---------- */

export const evidenceOf = (run: Pick<Run, "evidence">): EvidenceReport | null =>
  isV1<EvidenceReport>(run.evidence) ? run.evidence : null;

export function mutationOf(run: Pick<Run, "evidence" | "mutation">): MutationReport | null {
  const ev = evidenceOf(run);
  const m = ev?.mutation ?? run.mutation;
  return isV1<MutationReport>(m) ? m : null;
}

export { verificationOf };

export const percent = (score: number | null | undefined) => (score == null ? null : `${(score * 100).toFixed(1)}%`);

export const decisionLabel = (d: Review["decision"]) =>
  d === "approve" ? "Accepted" : d === "reject" ? "Rejected" : "Edit requested";

/** How long the pipeline took, only when the stored timestamps allow it (created → final progress update). */
export function elapsedSeconds(run: Run): number | null {
  if (run.status !== "completed" || !run.progress?.updated_at) return null;
  const s = Date.parse(run.created_at), e = Date.parse(run.progress.updated_at);
  return Number.isFinite(s) && Number.isFinite(e) && e >= s ? (e - s) / 1000 : null;
}

/* ---------- pipeline stages ---------- */

export type StageState = "pending" | "running" | "completed" | "failed" | "awaiting";
export interface Stage { key: string; label: string; state: StageState; note?: string }

const STAGE_INDEX: Record<string, number> = {
  queued: 0, starting: 0, translating: 0,
  comparing: 1,
  mutation_testing: 2, generating_tests: 2, reverifying: 2, rescoring_mutations: 2,
  awaiting_review: 3,
};
export const STAGE_LABELS = ["Understand & Translate", "Execute & Verify", "Challenge & Improve", "Review & Approve"];

/** Stage states come from the run's lifecycle and from stored evidence. A stage is only
 *  "completed" when the evidence it produces exists; progress text alone never completes one. */
/** `decision` is the server's `latest_human_decision`: review rows alone cannot tell a retired approval. */
export function pipelineStages(run: Run, decision: Review["decision"] | null = null): Stage[] {
  const hasCandidate = !!run.python_source?.trim();
  const v = verificationOf(run);
  const hasVerification = !!v && v.total > 0;
  const hasMutation = !!mutationOf(run);
  const done = [hasCandidate, hasVerification, hasMutation];
  const stage = run.progress?.stage ?? "";
  const at = STAGE_INDEX[stage];
  const states: StageState[] = ["pending", "pending", "pending", "pending"];

  if (run.status === "running" && at !== undefined && at <= 2) {
    for (let i = 0; i < 3; i++) states[i] = i < at && done[i] ? "completed" : i === at ? "running" : "pending";
  } else if (run.status === "failed") {
    const failedAt = at !== undefined && at <= 2 ? at : done.findIndex((d) => !d);
    for (let i = 0; i < 3; i++) states[i] = done[i] && (failedAt < 0 || i < failedAt || stage === "incomplete") ? "completed" : i === failedAt ? "failed" : "pending";
  } else if (run.status === "completed") {
    for (let i = 0; i < 3; i++) states[i] = done[i] ? "completed" : "pending";
    states[3] = decision ? (decision === "approve" ? "completed" : "failed") : "awaiting";
  }
  const notes: Record<number, string> = {};
  if (states[3] === "awaiting") notes[3] = "Awaiting human review";
  if (run.status === "completed" && decision) notes[3] = decisionLabel(decision);
  return STAGE_LABELS.map((label, i) => ({ key: `s${i + 1}`, label, state: states[i], note: notes[i] }));
}

/* ---------- failure explanations ---------- */

export interface Failure { headline: string; explanation: string; code: string | null; technical: string }

const CODES: Record<string, string> = {
  transient: "The AI provider was temporarily unavailable, so no Python candidate was produced. Nothing is wrong with the COBOL source; try again later.",
  quota: "The AI provider's API usage limit was reached. No Python candidate was produced.",
  configuration: "Gemini is not configured on this backend, so the COBOL could not be translated.",
  dependency: "A required component for the Gemini integration is not installed on the backend.",
  input_budget: "The COBOL source and instructions exceeded the allowed request size.",
  token_overrun: "The AI response exceeded the token budget and was discarded.",
  module_names: "The program names do not give distinct Python module names.",
  module_mapping: "The AI answer did not hold exactly one Python module per COBOL program, so it was not accepted.",
  module_dependencies: "The generated modules did not import each other as the COBOL programs CALL each other, so they were not accepted.",
  api_failure: "The AI provider rejected the request. No Python candidate was produced.",
  invalid_response: "The AI provider returned an answer that could not be used. No candidate was accepted.",
  candidate_syntax: "The generated Python did not parse, so it was not accepted.",
  candidate_protocol: "The generated Python did not follow the required input and output protocol, so it was not accepted.",
  candidate_dependency: "The generated Python used a dependency that is not permitted, so it was not accepted.",
  source_mapping: "The generated Python could not be linked back to the COBOL source, so it was not accepted.",
  unrecognized: "The AI step stopped with a failure code this page does not recognise.",
};

/** Parses the sanitized pipeline failure message. Only a fixed set of codes is explained; the raw text is shown as a code. */
export function parseFailure(run: Pick<Run, "status" | "progress">): Failure | null {
  if (run.status !== "failed") return null;
  const message = run.progress?.message ?? "";
  const m = /^Pipeline stopped \((\w+)(?:: (\w+))?\)/.exec(message);
  const [, kind, code] = m ?? [];
  if (kind === "IntelligenceError") {
    const c = code && code in CODES ? code : "unrecognized";
    return { headline: "Translation failed", explanation: CODES[c], code: code ?? null, technical: message };
  }
  if (kind === "BudgetExceeded")
    return { headline: "Run stopped at a limit", code: kind, technical: message,
      explanation: "The run reached one of its limits for time, program executions or AI requests before it finished." };
  if (kind)
    return { headline: "Run failed", code: kind, technical: message, explanation: "Something unexpected stopped the pipeline." };
  return { headline: "Run failed", code: null, technical: message,
    explanation: message ? "The pipeline stopped before it finished." : "No reason was recorded." };
}

/* ---------- limitations & gaps ---------- */

/** Survivors with their rule association and whether a test could be generated for them. */
export function gapRows(run: Run) {
  const mut = mutationOf(run), ev = evidenceOf(run);
  const generated = ev?.generated_tests ?? [];
  const limits = ev?.limitations ?? [];
  return (mut?.mutants ?? []).filter((m) => m.status === "survived").map((m) => {
    const tests = generated.filter((g) => g.target_mutant_ids.includes(m.id));
    const reason = limits.find((l) => l.startsWith(`${m.id}: missing`)) ?? limits.find((l) => l.startsWith(`${m.id}:`)) ?? null;
    return { mutant: m, tests, reason: reason ? reason.slice(m.id.length + 2) : null };
  });
}

export interface Finding { tone: "ok" | "warn" | "bad"; text: string }

/** Plain statements the reviewer should see before deciding. Built only from stored data. */
export function keyFindings(run: Run, view: EvidenceView | null): Finding[] {
  const out: Finding[] = [];
  const v: VerificationReport | null = verificationOf(run), mut = mutationOf(run), ev = evidenceOf(run);
  if (v) out.push(v.matched === v.total && !v.errored
    ? { tone: "ok", text: `All executed tests matched (${v.matched} of ${v.total}).` }
    : { tone: "bad", text: `${v.mismatched} mismatched and ${v.errored} errored of ${v.total} executed tests.` });
  else out.push({ tone: "warn", text: "No verification report is available." });
  if (mut) out.push(mut.survived > 0
    ? { tone: "warn", text: `Mutation score ${percent(mut.score)}: ${mut.killed} killed, ${mut.survived} survived of ${mut.total}.` }
    : { tone: "ok", text: `Mutation score ${percent(mut.score)}: ${mut.killed} of ${mut.total} killed.` });
  else out.push({ tone: "warn", text: "Mutation analysis was not evaluated." });
  const gen = ev?.generated_tests ?? [];
  out.push({ tone: gen.length ? "ok" : "warn", text: gen.length ? `${gen.length} generated test${gen.length === 1 ? "" : "s"}.` : "No generated tests." });
  const cov = mappingCoverage(run.business_rules);
  if (cov.total) out.push({ tone: cov.mapped === cov.total ? "ok" : "warn", text: `Rule mapping: ${cov.mapped} of ${cov.total} rules mapped to Python code.` });
  const unsupported = ev?.unsupported_constructs ?? [];
  if (unsupported.length) out.push({ tone: "warn", text: `${unsupported.length} unsupported COBOL construct${unsupported.length === 1 ? "" : "s"} flagged.` });
  if (view?.stale) out.push({ tone: "bad", text: "The evidence is stale for the current candidate." });
  return out;
}
