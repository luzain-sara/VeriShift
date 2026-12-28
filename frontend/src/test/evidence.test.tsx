import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import AITestResults from "../components/kokonutui/ai-test-results";
import type { CaseComparison, EvidenceView, Run } from "../api/types";
import { caseState, caseStates, describeStates, outcome } from "../lib/runState";
import { approval, findings, status } from "../lib/view";

const item = (id: string, verdict: CaseComparison["verdict"]) => ({ test_case_id: id, verdict }) as CaseComparison;
const run = (verdicts: CaseComparison["verdict"][], over: Partial<Run> = {}, ids = verdicts.length) => {
  const cases = verdicts.map((v, i) => item(`T${i + 1}`, v));
  const matched = verdicts.filter((v) => v === "match").length, mismatched = verdicts.filter((v) => v === "mismatch").length;
  return {
    status: "completed", progress: null, evidence: null,
    test_cases: Array.from({ length: ids }, (_, i) => ({ id: `T${i + 1}`, stdin: "" })),
    verification: verdicts.length
      ? { schema_version: "1", execution_mode: "docker", total: verdicts.length, matched, mismatched, errored: verdicts.length - matched - mismatched, cases }
      : null,
    ...over,
  } as unknown as Run;
};

describe("what happened to each case", () => {
  it("keeps passed, mismatch, execution error and not executed apart", () => {
    expect((["match", "mismatch", "python_error", "cobol_error", "truncated", "unavailable", "infra_error"] as const).map(caseState))
      .toEqual(["passed", "mismatch", "error", "error", "error", "error", "not_executed"]);
    expect(describeStates(caseStates(run(["match", "mismatch", "python_error", "infra_error"]))))
      .toBe("1 of 4 passed · 1 behavioural mismatch · 1 execution error · 1 not executed");
  });

  it("names a case without a result pending, skipped or not executed", () => {
    const last = (r: Run) => caseStates(r).at(-1)!.state;
    expect(last(run([], { status: "running" }, 1))).toBe("pending");
    expect(last(run([], { status: "pending" }, 1))).toBe("pending");
    expect(last(run(["match"], {}, 2))).toBe("skipped");
    expect(last(run([], { status: "failed" }, 1))).toBe("not_executed");
  });

  it("never reports an unexecuted case as a difference or a failure", () => {
    const nothing = run(["infra_error", "infra_error"], { status: "failed" });
    expect(findings(nothing)).toMatchObject({ failed: [], notExecuted: 2 });
    expect(outcome(nothing, false)).toMatchObject({ tone: "warn", title: "2 of 2 test cases were not executed" });
    const view = { stale: false, trust: { server_generated: true } } as EvidenceView;
    expect(status(nothing, view)).toEqual({ text: "2 of 2 cases not executed", tone: "warn" });
  });

  it("still reports a real mismatch as bad", () => {
    const mixed = run(["mismatch", "infra_error"]);
    expect(findings(mixed).failed.map((c) => c.test_case_id)).toEqual(["T1"]);
    expect(outcome(mixed, false).tone).toBe("bad");
  });

  it("keeps approval blocked when the server says verification is incomplete", () => {
    const view = { stale: false, candidate_sha256: "a", trust: { approval_eligible: false, approval_blockers: ["2 cases were not executed."], evidence_revision: "r" } } as unknown as EvidenceView;
    expect(approval(run(["infra_error"], { status: "failed" }), view, false)).toEqual({ ready: null, blockers: ["2 cases were not executed."] });
  });
});

describe("results widget", () => {
  it("does not show a pass or claim tests ran when nothing was executed", () => {
    const { container } = render(<AITestResults suites={[{ id: "s", name: "s", tests: [{ name: "T1: Not executed", status: "skip" }] }]} />);
    expect(container.querySelector("[data-state]")).toHaveAttribute("data-state", "incomplete");
    expect(container).toHaveTextContent("Ran 0 tests");
  });
});
