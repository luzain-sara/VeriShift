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
  image_id?: string | null;
  runtime_version?: string | null;
  attempts?: number | null;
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
  trust?: EvidenceTrust | null;
  source_files?: SourceFile[] | null;
  submitted_from?: string | null;
  project_id?: number | null;
  snapshot_id?: number | null;
  module_path?: string | null;
  source_map?: SourceSegment[] | null;
  candidate_version?: number | null;
}

export interface EvidenceTrust {
  server_generated: boolean;
  approval_eligible: boolean;
  approval_blockers: string[];
  evidence_revision?: string | null;
}
export interface SourceFile { path: string; language: string; role: "entry_point" | "program" | "copybook" | "module"; sha256: string }
export interface SourceSegment { start: number; end: number; path: string; path_start: number; path_end: number }

export interface Review {
  id: number;
  run_id: number;
  reviewer: string;
  decision: ReviewDecision;
  comment: string;
  target: string | null;
  created_at: string;
  candidate_sha256?: string | null;
  evidence_revision?: string | null;
}

// ---------- v1 reports ----------
export interface OutputDiff { channel: string; line: number | null; expected: string; actual: string }

export interface CaseComparison {
  test_case_id: string;
  origin: TestOrigin;
  verdict: "match" | "mismatch" | "cobol_error" | "python_error" | "infra_error" | "truncated" | "unavailable";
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
  completeness?: MutationCompleteness | null;
}

export interface MutationCompleteness {
  complete: boolean; limit_reached: boolean; planned: number; evaluated: number; killed: number; survived: number;
  timeout: number; invalid: number; inconclusive: number; untested: number; not_rescored: number; score_denominator: number;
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
  trust: EvidenceTrust;
  /** True only for a current approve of verified, real-sandbox evidence. Absent on older backends. */
  acceptance?: { verification_state: string; verified_acceptance: boolean } | null;
}

export interface Health { status: string; docker: { available: boolean; detail: string }; translation?: { available: boolean; model: string | null } }

export function isV1<T>(x: unknown): x is T {
  return !!x && typeof x === "object" && (x as { schema_version?: unknown }).schema_version === "1";
}

// ---------- projects, versions, proposals ----------
export interface Project { id: number; name: string; description: string; created_at: string }
export interface Snapshot { id: number; project_id: number; digest: string; file_count: number; total_bytes: number; created_at: string }
export interface ProjectRun { id: number; name: string; status: RunStatus; snapshot_id: number; module_path: string; candidate_version?: number | null }
export interface ProjectDetail extends Project { snapshots: Snapshot[]; runs: ProjectRun[] }
export interface SnapshotFile { path: string; kind: string; program_ids: string[]; entry_point: boolean; sha256: string; size_bytes: number }
export interface Origin { repository: string; ref: string; commit_sha: string; subdirectory: string; skipped_count: number; created_at: string }
export interface ProjectFiles { project_id: number; snapshot: Snapshot; files: SnapshotFile[]; origins?: Origin[] }
export interface Issue { code: string; path: string; line: number; name: string; message: string; blocking: boolean }
export interface Dependencies {
  edges: { kind: string; from: string; line: number; name: string; status: string; to: string[] }[];
  issues: Issue[];
  module: { path: string; supported: boolean; issues: Issue[]; used_files: string[]; explanation: string } | null;
}
export interface ModuleRules {
  complete: boolean; limitations: string[];
  rules: { id: string; kind: string; condition_text: string | null; actions: string[]; lines: number[]; source_refs: SourceRef[] }[];
}
export interface Version { version: number; candidate_sha256: string; origin: string; created_at: string; python_source: string }
export interface VersionList { run_id: number; current_version: number | null; current_candidate_sha256: string | null; versions: Version[] }
export interface AiCall { id: number; operation: string; requested_model: string; model: string | null; duration_ms: number; input_tokens: number | null; output_tokens: number | null; total_tokens: number | null; outcome: string; estimated_cost_usd: number | null; created_at: string }
export interface AiUsage { calls: AiCall[]; status: "recorded" | "pending" | "unavailable" }
export interface RepairProposal {
  id: number; status: string; attempt: number; base_sha256: string; reason: string; uncertainties: string[];
  mismatched_before?: number | null;
  diff: string | null; error_code: string | null; model: string | null;
  verification_after: { status: string; execution_mode?: string | null; total?: number | null; matched?: number | null } | null;
}
export interface TestProposal { test_case: Partial<TestCase> & Record<string, unknown>; rationale: string[]; target_mutant_ids: string[]; expected?: Record<string, string> | null; expected_source: string; status: string }
export interface SourceRef { path: string; start_line: number; end_line: number }
export interface RunRule {
  rule_id: string | null; description: unknown; expected_behavior: unknown; extraction: string; reference_status: string;
  verification_status: string; execution_mode: string | null; source_refs: SourceRef[];
}
export interface ExtractedRule {
  id: string; kind: string; extraction: string; proven: boolean; condition_text: string | null; semantics: string;
  reasons: string[]; source_refs: SourceRef[];
}
export interface MainframeStatus { configured: boolean; host: string | null; allowed_datasets: string[]; problem: string | null }
