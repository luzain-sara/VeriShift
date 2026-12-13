import type { BusinessRule, EvidenceReport, EvidenceView, MutationReport, Run, VerificationReport } from "../api/types";
import { makeRun } from "./fixtures";

/** Test fixture shaped like a completed production run: 10/10 matched, 2/6 mutants killed, no generated tests,
 *  2 of 6 rules mapped to Python. Not fetched from the backend; tests only. */
const HASH = "7a185c7085a9190dcb385391ba8a4e8b87a6327652b5f0ea87f43367f9a99dee";

const exec = (id: string, mode: "docker" | "mock" = "docker") => ({
  test_case_id: id, status: "ok" as const, exit_code: 0, stdout: "OK\n", stderr: "", output_files: {}, duration_ms: 5, truncated: false, execution_mode: mode,
});

export const rules = (): BusinessRule[] => [
  { id: "R-001", description: "Validate input records.", cobol_lines: [48, 60, 62, 78], python_lines: [17, 31], condition: "c" },
  { id: "R-002", description: "Range checks.", cobol_lines: [80, 96], python_lines: [], condition: "c" },
  { id: "R-003", description: "Interest calculation.", cobol_lines: [113, 116], python_lines: [], condition: "c" },
  { id: "R-004", description: "Late penalty.", cobol_lines: [113, 120], python_lines: [], condition: "c" },
  { id: "R-005", description: "Total due.", cobol_lines: [109, 111, 122, 123], python_lines: [], condition: "c" },
  { id: "R-006", description: "Process until END.", cobol_lines: [33, 41, 43, 44, 106], python_lines: [12, 14, 32, 33], condition: "c" },
];

export function verification(over: Partial<VerificationReport> = {}): VerificationReport {
  const ids = Array.from({ length: 10 }, (_, i) => `T-${String(i + 1).padStart(3, "0")}`);
  return {
    schema_version: "1", execution_mode: "docker", cobol_sha256: "b44a4f10", candidate_sha256: HASH,
    policy: { exact: true, allowed_normalizations: [] }, total: 10, matched: 10, mismatched: 0, errored: 0,
    cases: ids.map((id) => ({ test_case_id: id, origin: "initial" as const, verdict: "match" as const, cobol: exec(id), python: exec(id), diffs: [], normalizations_applied: [] })),
    ...over,
  };
}

export function mutation(): MutationReport {
  const m = (id: string, line: number, description: string, status: "killed" | "survived", rule_ids: string[]) =>
    ({ id, operator: "comparison_boundary", rule_ids, line, col: 1, description, source_sha256: "ab".repeat(32), status, killed_by: status === "killed" ? ["T-001"] : [] });
  return {
    schema_version: "1", execution_mode: "docker", candidate_sha256: HASH, total: 6, killed: 2, survived: 4, timeout: 0, invalid: 0,
    suspected_equivalent: 0, score: 2 / 6,
    mutants: [m("M-1", 12, "== -> !=", "killed", ["R-006"]), m("M-2", 16, "threshold 4 -> 3", "killed", ["R-001"]),
      m("M-3", 24, "< -> <=", "survived", []), m("M-4", 24, "< -> <=", "survived", []), m("M-5", 24, "> -> >=", "survived", []), m("M-6", 24, "< -> <=", "survived", [])],
  };
}

export function evidence(over: Partial<EvidenceReport> = {}): EvidenceReport {
  return {
    schema_version: "1", run_id: 4, execution_mode: "docker", candidate_sha256: HASH, verification: verification(), mutation: mutation(),
    generated_tests: [], repairs: [],
    unsupported_constructs: [{ construct: "FUNCTION TEST-NUMVAL", line: 60, note: "uses Decimal" }],
    limitations: ["R-002: Python source mapping is missing.", "M-3: missing source-linked rule context; no guessed test"], final_decision: null, ...over,
  };
}

export function completedRun(over: Partial<Run> = {}): Run {
  return makeRun({
    id: 4, name: "Loan Processing — real run", status: "completed", python_source: "print('x')\n", business_rules: rules(),
    test_cases: Array.from({ length: 10 }, (_, i) => ({ id: `T-${String(i + 1).padStart(3, "0")}`, stdin: "L|1|1|1\nEND\n", origin: "initial" as const })),
    evidence: evidence() as never, verification: verification() as never, mutation: mutation() as never,
    created_at: "2026-12-13T09:33:49Z",
    progress: { stage: "awaiting_review", completed: null, total: null, message: "Human review required", updated_at: "2026-12-13T09:35:11Z" },
    ...over,
  });
}

export const view = (over: Partial<EvidenceView> = {}): EvidenceView => ({
  run_id: 4, status: "completed", candidate_sha256: HASH, evidence: evidence() as never, verification: verification() as never,
  mutation: mutation() as never, execution_modes: ["docker"], stale: false, stale_reasons: [], ...over,
});
