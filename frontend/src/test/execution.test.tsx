import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ExecutionPanel } from "../components/ExecutionPanel";
import { mockFetch } from "./fetchMock";
import { execResult } from "./fixtures";

describe("ExecutionPanel (mocked API)", () => {
  it("runs identical test cases for COBOL and Python and shows raw results", async () => {
    const calls = mockFetch({ "POST /api/execute": (b: unknown) => ({ json: {
      language: (b as { language: string }).language, mode: "isolated", compile: null,
      results: [execResult({ stdout: (b as { language: string }).language === "cobol" ? "1.00\n" : "1.0\n" })] } }) });
    const u = userEvent.setup();
    render(<ExecutionPanel cobolSource="C" pythonSource="P" testCases={[{ id: "TC1", stdin: "1\n" }]} onTestCasesChange={() => {}} />);
    await u.click(screen.getByText("Run COBOL + Python"));
    expect(calls.map((c) => (c.body as { language: string }).language).sort()).toEqual(["cobol", "python"]);
    expect(calls[0].body).toMatchObject({ test_cases: [{ id: "TC1", stdin: "1\n" }], mode: "isolated" });
    expect(await screen.findByText("NO")).toBeInTheDocument();
  });

  it("shows infra errors when Docker is unavailable instead of fake success", async () => {
    mockFetch({ "POST /api/execute": { language: "cobol", mode: "isolated", compile: null,
      results: [execResult({ status: "infra_error", exit_code: null, stdout: "", stderr: "docker not available" })] } });
    const u = userEvent.setup();
    render(<ExecutionPanel cobolSource="C" pythonSource="" testCases={[{ id: "TC1" }]} onTestCasesChange={() => {}} />);
    await u.click(screen.getByText("Run COBOL + Python"));
    expect(await screen.findByText("infra_error")).toBeInTheDocument();
    expect(screen.getByText("docker not available")).toBeInTheDocument();
    expect(screen.getByText("not executed")).toBeInTheDocument();
    expect(screen.queryByText("DOCKER")).not.toBeInTheDocument();
  });

  it("explains that batch mode compiles once and isolates each case", async () => {
    const u = userEvent.setup();
    render(<ExecutionPanel cobolSource="C" pythonSource="" testCases={[]} onTestCasesChange={() => {}} />);
    await u.selectOptions(screen.getByLabelText("execution mode"), "batch");
    expect(screen.getByText(/compiles COBOL once, then executes each test case in its own\s+isolated container/)).toBeInTheDocument();
  });
});
