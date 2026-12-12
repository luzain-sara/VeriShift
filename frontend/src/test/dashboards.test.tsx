import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { VerificationDashboard } from "../components/VerificationDashboard";
import { MutationDashboard } from "../components/MutationDashboard";
import { EvidencePanel } from "../components/EvidencePanel";
import { evidenceView, sampleEvidence } from "./fixtures";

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
    expect(screen.getByText("Targeted generated tests")).toBeInTheDocument();
    expect(screen.getByText(/Boundary balance/)).toBeInTheDocument();
  });

  it("evidence: stale warning and no machine final decision", () => {
    render(<EvidencePanel view={evidenceView({ evidence: sampleEvidence, execution_modes: ["mock"], stale: true,
      stale_reasons: ["evidence was produced for a different candidate"] }) as never} />);
    expect(screen.getByRole("alert")).toHaveTextContent("STALE");
    expect(screen.getByText(/Only a human reviewer approves or rejects/)).toBeInTheDocument();
  });
});
