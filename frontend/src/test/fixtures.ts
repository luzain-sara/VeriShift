import sample from "../mocks/sampleRun.json";
import type { EvidenceReport, ExecResult, Run } from "../api/types";

export const sampleEvidence = sample.evidence as unknown as EvidenceReport;

export function makeRun(over: Partial<Run> = {}): Run {
  return {
    id: 1, name: "demo", status: "pending", created_at: "2026-12-12T10:00:00+00:00",
    cobol_source: sample.cobol_source, python_source: sample.python_source,
    business_rules: null, test_cases: [{ id: "TC1", stdin: "100\n0.12\n" }], unsupported_constructs: null,
    verification: null, mutation: null, evidence: null, progress: null, ...over,
  };
}

export function execResult(over: Partial<ExecResult> = {}): ExecResult {
  return { test_case_id: "TC1", status: "ok", exit_code: 0, stdout: "1.00\n", stderr: "", output_files: {},
           duration_ms: 1, truncated: false, execution_mode: "docker", ...over };
}

export const evidenceView = (over = {}) => ({
  run_id: 1, status: "pending", candidate_sha256: null, evidence: null, verification: null, mutation: null,
  execution_modes: [], stale: false, stale_reasons: [], ...over,
});
