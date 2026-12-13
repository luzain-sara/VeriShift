import { describe, expect, it } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { VerificationReport } from "../api/types";
import { acceptBlocked, outcome } from "../lib/runState";
import { WorkspaceHost } from "./host";
import { mockFetch } from "./fetchMock";
import { evidenceView, makeRun } from "./fixtures";

const caseOf = (id: string) => ({ test_case_id: id, verdict: "match" });
const report = (ids: string[]): VerificationReport => ({
  schema_version: "1", execution_mode: "docker", cobol_sha256: "c", candidate_sha256: "p",
  policy: { exact: true, allowed_normalizations: [] }, total: ids.length, matched: ids.length, mismatched: 0,
  errored: 0, cases: ids.map(caseOf) } as never);
const twoCases = [{ id: "TC1", stdin: "1\n" }, { id: "TC2", stdin: "2\n" }];

describe("results that do not cover the current test cases", () => {
  const run = makeRun({ status: "completed", test_cases: twoCases, verification: report(["TC1"]) as never });

  it("are not reported as covering the new case", () => {
    const o = outcome(run, false);
    expect(o.tone).toBe("warn");
    expect(o.title).toBe("Results do not cover every test case");
    expect(o.detail).toMatch(/TC2/);
  });

  it("block Accept with the reason", () => {
    const view = evidenceView({ status: "completed", candidate_sha256: "p", verification: report(["TC1"]) }) as never;
    expect(acceptBlocked(run, view, false)).toMatch(/do not cover.*TC2/);
  });
});

describe("adding a test case", () => {
  it("says it verifies again and shows the run waiting with old results cleared", async () => {
    const before = makeRun({ status: "completed", verification: report(["TC1"]) as never });
    const after = makeRun({ status: "pending", test_cases: [...before.test_cases!, { id: "TC2", stdin: "X\n", origin: "manual" }],
      progress: { stage: "queued", completed: null, total: null, message: "Test cases changed; previous reports cleared", updated_at: null } });
    let current = before;
    mockFetch({
      "GET /api/runs/1": () => ({ status: 200, json: current }), "GET /api/runs/1/reviews": [],
      "GET /api/runs/1/evidence": () => ({ status: 200, json: evidenceView({ status: current.status }) }),
      "GET /api/runs/1/progress": () => ({ status: 200, json: { run_id: 1, status: current.status, progress: current.progress } }),
      "PATCH /api/runs/1": () => { current = after; return { status: 200, json: after }; },
    });
    const u = userEvent.setup();
    render(<WorkspaceHost runId={1} tab="results" />);
    expect(await screen.findByText(/Adding a case clears the current results and verifies the run again/)).toBeInTheDocument();
    expect(screen.queryByText(/does not verify the run again/)).not.toBeInTheDocument();
    await u.type(screen.getByLabelText("new test case stdin"), "X");
    await u.click(screen.getByText("Add case"));
    await waitFor(() => expect(screen.getByLabelText("pipeline progress")).toHaveTextContent("Waiting to start"));
    expect(screen.getByText(/Test case saved.*verification/i)).toBeInTheDocument();
  });

  it("shows why the server refused it", async () => {
    mockFetch({ "GET /api/runs/1": makeRun(), "GET /api/runs/1/reviews": [], "GET /api/runs/1/evidence": evidenceView(),
      "PATCH /api/runs/1": () => ({ status: 409, json: { detail: "cannot change the Python candidate or test cases while the run is running" } }) });
    const u = userEvent.setup();
    render(<WorkspaceHost runId={1} tab="results" />);
    await u.type(await screen.findByLabelText("new test case stdin"), "X");
    await u.click(screen.getByText("Add case"));
    expect(await screen.findByRole("alert")).toHaveTextContent("while the run is running");
  });
});
