import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { VerificationDashboard } from "../components/VerificationDashboard";
import { MutationDashboard } from "../components/MutationDashboard";
import { sampleEvidence } from "./fixtures";

describe("dashboards render the v1 contracts", () => {
  it("verification: counts, mismatch diff and MOCK badge come from the report", () => {
    const { container } = render(<VerificationDashboard report={sampleEvidence.verification} />);
    expect(screen.getByText("MOCK — not real execution")).toBeInTheDocument();
    expect(screen.getByText("mismatched").previousSibling).toHaveTextContent(String(sampleEvidence.verification!.mismatched));
    // leading spaces in COBOL output are significant and must be shown exactly
    expect(container.querySelector("pre.exp")!.textContent).toBe('- "      -0.00"');
    expect(container.querySelector("pre.act")!.textContent).toBe('+ "       0.00"');
  });

  it("legacy untyped reports are shown raw, not interpreted", () => {
    render(<VerificationDashboard report={{ passed: 5 }} />);
    expect(screen.getByText(/Untyped legacy report/)).toBeInTheDocument();
  });

  it("mutation: survivors are not presented as candidate defects; null score shows a dash", () => {
    const m = { ...sampleEvidence.mutation!, total: 0, killed: 0, survived: 0, mutants: [], score: null };
    render(<MutationDashboard report={m} />);
    expect(screen.getByText(/not proof that the actual candidate is defective/)).toBeInTheDocument();
    expect(screen.getByText("score").previousSibling).toHaveTextContent("—");
  });

  it("mutation: lists generated tests with COBOL validation status", () => {
    render(<MutationDashboard report={sampleEvidence.mutation} generated={sampleEvidence.generated_tests} />);
    expect(screen.getByRole("table", { name: "generated tests" })).toBeInTheDocument();
    expect(screen.getByText(/Boundary balance/)).toBeInTheDocument();
  });

  it("mutation: a mutant without a rule association says so instead of guessing", () => {
    const m = { ...sampleEvidence.mutation!, mutants: [{ ...sampleEvidence.mutation!.mutants[0], rule_ids: [] }] };
    render(<MutationDashboard report={m} />);
    expect(screen.getByText("no rule association")).toBeInTheDocument();
  });

  it("a missing mutation report is shown as not evaluated, not as a zero score", () => {
    render(<MutationDashboard report={null} />);
    expect(screen.getByText("Mutation analysis was not evaluated")).toBeInTheDocument();
  });
});
