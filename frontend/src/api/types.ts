// Mirrors backend/app/schemas.py and backend/app/reports.py (schema_version "1").
// Keep in sync with the Pydantic models; they are the source of truth.

export type Language = "cobol" | "python";
export type ExecStatus = "ok" | "runtime_error" | "compile_error" | "timeout" | "infra_error";
export type ExecutionMode = "docker" | "mock";
export type RunStatus = "pending" | "running" | "completed" | "failed";
export type ReviewDecision = "approve" | "reject" | "needs_changes";
export type TestOrigin = "initial" | "heldout" | "generated" | "manual";

export interface TestCase {
  id: string;
  stdin?: string;
  files?: Record<string, string>;
  output_files?: string[];
  origin?: TestOrigin | null;
  rule_ids?: string[];
  description?: string | null;
}

export interface ExecResult {
  test_case_id: string;
  status: ExecStatus;
  exit_code: number | null;
  stdout: string;
  stderr: string;
  output_files: Record<string, string>;
  duration_ms: number;
  truncated: boolean;
  execution_mode: ExecutionMode;
}

export interface CompileResult {
  status: "ok" | "compile_error" | "timeout" | "infra_error" | "not_applicable";
  stderr: string;
  duration_ms: number;
}

export interface ExecuteRequest {
  language: Language;
  source: string;
  test_cases: TestCase[];
  timeout_seconds?: number;
  mode?: "isolated" | "batch";
}

export interface ExecuteResponse {
  language: Language;
  results: ExecResult[];
  mode: "isolated" | "batch";
  compile: CompileResult | null;
}

export interface Progress {
  stage: string;
  completed: number | null;
  total: number | null;
  message: string;
  updated_at: string | null;
}

export interface BusinessRule {
  id: string;
  description: string;
  cobol_lines?: [number, number] | number[];
  [k: string]: unknown;
}

export interface Run {
  id: number;
  name: string;
  status: RunStatus;
  created_at: string;
  cobol_source: string;
  python_source: string | null;
  business_rules: BusinessRule[] | null;
  test_cases: TestCase[] | null;
  unsupported_constructs: Record<string, unknown>[] | null;
  verification: Record<string, unknown> | null;
  mutation: Record<string, unknown> | null;
  evidence: Record<string, unknown> | null;
  progress: Progress | null;
}

export interface Review {
  id: number;
  run_id: number;
  reviewer: string;
  decision: ReviewDecision;
  comment: string;
  target: string | null;
  created_at: string;
}

// ---------- v1 reports ----------
export interface OutputDiff { channel: string; line: number | null; expected: string; actual: string }

export interface CaseComparison {
  test_case_id: string;
  origin: TestOrigin;
  verdict: "match" | "mismatch" | "cobol_error" | "python_error" | "infra_error" | "truncated";
  cobol: ExecResult;
  python: ExecResult;
  diffs: OutputDiff[];
  normalizations_applied: string[];
}

export interface VerificationReport {
  schema_version: "1";
  execution_mode: ExecutionMode;
  cobol_sha256: string;
  candidate_sha256: string;
  policy: { exact: boolean; allowed_normalizations: string[] };
  total: number; matched: number; mismatched: number; errored: number;
  cases: CaseComparison[];
}

export interface Mutant {
  id: string; operator: string; rule_ids: string[]; line: number; col: number | null;
  description: string; source_sha256: string;
  status: "killed" | "survived" | "timeout" | "invalid" | "suspected_equivalent";
  killed_by: string[];
}

export interface MutationReport {
  schema_version: "1";
  execution_mode: ExecutionMode;
  candidate_sha256: string;
  total: number; killed: number; survived: number; timeout: number; invalid: number;
  suspected_equivalent: number;
  score: number | null;
  mutants: Mutant[];
}

export interface GeneratedTest {
  id: string; target_mutant_ids: string[]; rule_ids: string[]; case: TestCase;
  cobol_status: ExecStatus; kills_target: boolean; accepted: boolean; reason: string;
}

export interface EvidenceReport {
  schema_version: "1";
  run_id: number;
  execution_mode: ExecutionMode;
  candidate_sha256: string;
  verification: VerificationReport | null;
  mutation: MutationReport | null;
  generated_tests: GeneratedTest[];
  repairs: { iteration: number; candidate_sha256: string; reason: string; total: number; matched: number; mismatched: number }[];
  unsupported_constructs: { construct: string; line: number | null; note: string }[];
  limitations: string[];
  final_decision: null;
}

export interface EvidenceView {
  run_id: number;
  status: RunStatus;
  candidate_sha256: string | null;
  evidence: Record<string, unknown> | null;
  verification: Record<string, unknown> | null;
  mutation: Record<string, unknown> | null;
  execution_modes: ExecutionMode[];
  stale: boolean;
  stale_reasons: string[];
}

export interface Health { status: string; docker: { available: boolean; detail: string } }

export function isV1<T>(x: unknown): x is T {
  return !!x && typeof x === "object" && (x as { schema_version?: unknown }).schema_version === "1";
}
