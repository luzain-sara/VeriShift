import { describe, expect, it } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { Run, VerificationReport } from "../api/types";
import { OutcomeText } from "../components/OutcomeBanner";
import { RulesPanel, ruleLines } from "../components/RulesPanel";
import { parseRecords, SAMPLE_RECORDS, toRecords } from "../lib/records";
import { acceptBlocked, outcome, situation, stageLabel } from "../lib/runState";
import { RunsList } from "../pages/RunsList";
import { RunWorkspace } from "../pages/RunWorkspace";
import { mockFetch } from "./fetchMock";
import { evidenceView, makeRun, sampleEvidence } from "./fixtures";

const report = (over: Partial<VerificationReport> = {}): VerificationReport => ({
  schema_version: "1", execution_mode: "docker", cobol_sha256: "c", candidate_sha256: "p",
  policy: { exact: true, allowed_normalizations: [] }, total: 10, matched: 10, mismatched: 0, errored: 0, cases: [], ...over });
const verified = (over: Partial<VerificationReport> = {}, run: Partial<Run> = {}) =>
  makeRun({ status: "completed", verification: report(over) as never, ...run });
const view = (over: object = {}) =>
  evidenceView({ status: "completed", candidate_sha256: "p", verification: report(), ...over }) as never;
const progress = (stage: string, message = "") => ({ stage, completed: null, total: null, message, updated_at: null });

function serve(run: Run, evidence: unknown = evidenceView(), more = {}) {
  return mockFetch({ "GET /api/runs/1": run, "GET /api/runs/1/reviews": [], "GET /api/runs/1/evidence": evidence,
    "GET /api/runs/1/progress": { run_id: 1, status: run.status, progress: run.progress }, ...more });
}

describe("test records in the new-run form", () => {
  async function fill(u: ReturnType<typeof userEvent.setup>) {
    await u.type(screen.getByLabelText("run name"), "loans");
    await u.type(screen.getByLabelText("cobol source"), "PROGRAM");
  }

  it("sends one case per line with END added", async () => {
    const calls = mockFetch({ "GET /api/runs": [], "POST /api/runs": makeRun({ id: 7 }) });
    const u = userEvent.setup();
    let nav = "";
    render(<RunsList navigate={(h) => { nav = h; }} />);
    await fill(u);
    await u.type(screen.getByLabelText("test records"), "A1|10.00|5.00|1\n\n A2|20.00|5.00|2 \nEND");
    expect(screen.getByLabelText("test case count")).toHaveTextContent("2 test cases");
    await u.click(screen.getByText("Create run"));
    await waitFor(() => expect(nav).toBe("#/runs/7"));
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ name: "loans", cobol_source: "PROGRAM", test_cases: [
      { id: "TC1", stdin: "A1|10.00|5.00|1\nEND\n", origin: "manual" },
      { id: "TC2", stdin: "A2|20.00|5.00|2\nEND\n", origin: "manual" }] });
  });

  it("blocks malformed records and names the line", async () => {
    mockFetch({ "GET /api/runs": [] });
    const u = userEvent.setup();
    render(<RunsList navigate={() => {}} />);
    await fill(u);
    expect(screen.getByText(/saved but will not start/)).toBeInTheDocument();
    await u.type(screen.getByLabelText("test records"), "A1|10.00|5.00|1\nA2|20.00");
    expect(screen.getByText(/Line 2: expected/)).toBeInTheDocument();
    expect(screen.getByText("Create run")).toBeDisabled();
  });

  it("labels example records as sample data, on screen and in the stored cases", async () => {
    mockFetch({ "GET /api/runs": [] });
    const u = userEvent.setup();
    render(<RunsList navigate={() => {}} />);
    await u.click(screen.getByText("Use example records (sample data)"));
    expect(screen.getByText(`${SAMPLE_RECORDS.length} SAMPLE DATA`)).toBeInTheDocument();
    expect(parseRecords(SAMPLE_RECORDS.join("\n")).cases.every((c) => c.description === "Sample data")).toBe(true);
  });

  it("copies a run, keeping its candidate and reporting cases it cannot show", async () => {
    const old = makeRun({ name: "old", cobol_source: "COBOL", python_source: "x = 1\n",
      test_cases: [{ id: "a", stdin: "A1|1.00|1.00|1\nEND\n" }, { id: "b", stdin: "5\n" }] });
    const calls = mockFetch({ "GET /api/runs": [], "GET /api/runs/1": old, "POST /api/runs": makeRun({ id: 2 }) });
    const u = userEvent.setup();
    render(<RunsList navigate={() => {}} copyFrom={1} />);
    expect(await screen.findByDisplayValue("old (copy)")).toBeInTheDocument();
    expect(screen.getByText(/1 of its test cases are not single loan records/)).toBeInTheDocument();
    await u.click(screen.getByText("Create run"));
    await waitFor(() => expect(calls.find((c) => c.method === "POST")?.body).toMatchObject(
      { cobol_source: "COBOL", python_source: "x = 1\n", test_cases: [{ id: "TC1", stdin: "A1|1.00|1.00|1\nEND\n" }] }));
  });

  it("says when a run could not be copied or created", async () => {
    const down = () => ({ status: 502, json: {} });
    mockFetch({ "GET /api/runs": [], "GET /api/runs/1": down, "POST /api/runs": down });
    const u = userEvent.setup();
    const { unmount } = render(<RunsList navigate={() => {}} copyFrom={1} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Run 1 could not be copied: the backend could not be reached");
    unmount();
    render(<RunsList navigate={() => {}} />);
    await fill(u);
    await u.click(screen.getByText("Create run"));
    expect(await screen.findByRole("alert")).toHaveTextContent("The run was not created: the backend could not be reached");
    expect(screen.getByLabelText("cobol source")).toHaveValue("PROGRAM");
  });

  it("round-trips records", () => {
    expect(toRecords(parseRecords("A|1|1|1\nB|2|2|2").cases)).toEqual({ text: "A|1|1|1\nB|2|2|2", skipped: 0 });
  });

  it("warns about Docker only when the health endpoint says it is unavailable", () => {
    mockFetch({ "GET /api/runs": [] });
    const health = (available: boolean) => ({ status: "ok", docker: { available, detail: "" } });
    const { rerender } = render(<RunsList navigate={() => {}} health={null} />);
    expect(screen.queryByRole("note")).not.toBeInTheDocument();
    rerender(<RunsList navigate={() => {}} health={health(true)} />);
    expect(screen.queryByRole("note")).not.toBeInTheDocument();
    rerender(<RunsList navigate={() => {}} health={health(false)} />);
    expect(screen.getByRole("note")).toHaveTextContent("Docker is unavailable");
  });
});

describe("verification outcome", () => {
  it("is green only for a completed, current, real run in which every case matched", () => {
    expect(outcome(verified(), false)).toMatchObject({ tone: "ok", title: "Outputs match on all 10 test cases" });
  });

  it.each([
    ["differs", verified({ matched: 7, mismatched: 3 }), false, "3 of 10 test cases differ"],
    ["errored", verified({ matched: 9, errored: 1 }), false, "1 of 10 test cases could not be compared"],
    ["both", verified({ matched: 5, mismatched: 3, errored: 2 }), false, "3 of 10 test cases differ, 2 of 10 test cases could not be compared"],
    ["no report", makeRun({ status: "completed" }), false, "Not verified"],
    ["zero cases", verified({ total: 0, matched: 0 }), false, "Not verified"],
    ["untyped report", makeRun({ status: "completed", verification: { passed: 5 } }), false, "Not verified"],
    ["stale", verified(), true, "Results are out of date"],
    ["failed run", verified({}, { status: "failed" }), false, "Run failed after 10 test cases matched"],
    ["pending", verified({}, { status: "pending" }), false, "Not verified yet"],
    ["running", verified({}, { status: "running" }), false, "Verification in progress"],
    ["mock", verified({ execution_mode: "mock" }), false, "Outputs match on all 10 test cases"],
  ])("%s is never green", (_name, run, stale, title) => {
    const o = outcome(run, stale);
    expect(o.tone).not.toBe("ok");
    expect(o.title).toBe(title);
  });

  it("says so when the results are mocked", () => {
    expect(outcome(verified({ execution_mode: "mock" }), false).detail).toMatch(/no real program was executed/);
  });

  it("is shown on the run page, and never green in the list", async () => {
    serve(verified({ matched: 7, mismatched: 3 }));
    render(<RunWorkspace runId={1} />);
    expect(await screen.findByLabelText("verification outcome")).toHaveTextContent("3 of 10 test cases differ");
    const { container } = render(<OutcomeText run={verified()} />);
    expect(container.firstChild).toHaveClass("outcome-neutral");
    render(<OutcomeText run={verified({ execution_mode: "mock" })} />);
    expect(screen.getByText("MOCK: Outputs match on all 10 test cases")).toBeInTheDocument();
  });
});

describe("Accept", () => {
  it("is available only with current evidence for the stored candidate", () => {
    const run = verified();
    expect(acceptBlocked(run, view(), false)).toBeNull();
    expect(acceptBlocked(run, null, false)).toMatch(/not loaded/);
    expect(acceptBlocked(run, view(), true)).toMatch(/unsaved/);
    expect(acceptBlocked(run, view({ stale: true }), false)).toMatch(/different candidate/);
    expect(acceptBlocked(run, view({ candidate_sha256: "other" }), false)).toMatch(/different candidate/);
    expect(acceptBlocked(run, view({ verification: null }), false)).toMatch(/not been verified/);
    expect(acceptBlocked(verified({}, { status: "pending" }), view(), false)).toMatch(/not been verified/);
    expect(acceptBlocked(verified({}, { status: "failed" }), view(), false)).toMatch(/failed/);
    expect(acceptBlocked(verified({}, { status: "running" }), view(), false)).toMatch(/in progress/);
    expect(acceptBlocked(verified({}, { python_source: null }), view(), false)).toMatch(/no Python/);
  });

  it.each(["completed", "failed", "running"] as const)("is disabled with a reason on an unverified %s run; Reject still works", async (status) => {
    const calls = serve(makeRun({ status }), evidenceView({ status }), { "POST /api/runs/1/reviews": { id: 1 } });
    const u = userEvent.setup();
    render(<RunWorkspace runId={1} />);
    await u.click(await screen.findByRole("tab", { name: "evidence & review" }));
    expect(screen.getByText("Accept")).toBeDisabled();
    expect(screen.getByText(/Accept unavailable:/)).toBeInTheDocument();
    expect(screen.getByText("Edit")).toBeEnabled();
    await u.type(screen.getByLabelText("reviewer"), "r");
    await u.type(screen.getByLabelText("comment"), "no");
    await u.click(screen.getByText("Reject"));
    expect(calls.some((c) => c.method === "POST" && (c.body as { decision: string }).decision === "reject")).toBe(true);
  });

  it("names mock evidence on the button and beside it, and still records the approval", async () => {
    const calls = serve(verified({ execution_mode: "mock" }), view({ verification: report({ execution_mode: "mock" }) }),
      { "POST /api/runs/1/reviews": { id: 1 } });
    const u = userEvent.setup();
    render(<RunWorkspace runId={1} />);
    await u.click(await screen.findByRole("tab", { name: "evidence & review" }));
    const button = screen.getByRole("button", { name: "Accept mock result" });
    expect(button).toBeEnabled();
    expect(button.nextElementSibling).toHaveTextContent("MOCK — not real execution");
    expect(screen.queryByRole("button", { name: "Accept" })).not.toBeInTheDocument();
    await u.type(screen.getByLabelText("reviewer"), "r");
    await u.click(button);
    expect(calls.find((c) => c.method === "POST")!.body).toMatchObject({ decision: "approve", reviewer: "r" });
  });

  it("is enabled on a verified run", async () => {
    serve(verified(), view());
    const u = userEvent.setup();
    render(<RunWorkspace runId={1} />);
    await u.click(await screen.findByRole("tab", { name: "evidence & review" }));
    expect(screen.getByText("Accept")).toBeEnabled();
  });
});

describe("saving", () => {
  it("shows a failed test case save, keeps the text and does not list the case", async () => {
    serve(makeRun(), undefined, { "PATCH /api/runs/1": () => ({ status: 500, json: { detail: "database is locked" } }) });
    const u = userEvent.setup();
    render(<RunWorkspace runId={1} />);
    await u.type(await screen.findByLabelText("new test case stdin"), "X|1|1|1");
    await u.click(screen.getByText("Add case"));
    expect(await screen.findByRole("alert")).toHaveTextContent("The test case was not saved: database is locked");
    expect(screen.getByLabelText("new test case stdin")).toHaveValue("X|1|1|1");
    expect(screen.queryByText("TC2")).not.toBeInTheDocument();
  });

  it("shows a failed candidate save and keeps the edit", async () => {
    serve(makeRun(), undefined, { "POST /api/runs/1/candidate": () => ({ status: 409, json: { detail: "run is running" } }) });
    const u = userEvent.setup();
    render(<RunWorkspace runId={1} />);
    await u.type((await screen.findAllByTestId("monaco"))[1], "# mine");
    await u.type(screen.getByLabelText("editor name"), "r");
    await u.click(screen.getByText("Save candidate edit"));
    expect(await screen.findByRole("alert")).toHaveTextContent("The candidate was not saved: run is running");
    expect((screen.getAllByTestId("monaco")[1] as HTMLTextAreaElement).value).toContain("# mine");
  });
});

describe("test cases during a run", () => {
  it.each([["running", "comparing"], ["pending", "queued"]] as const)("cannot be changed while %s", async (status, stage) => {
    serve(makeRun({ status, progress: progress(stage) }));
    render(<RunWorkspace runId={1} />);
    expect(await screen.findByLabelText("new test case stdin")).toBeDisabled();
    expect(screen.getByText(/cannot be changed while the run is waiting or in progress/)).toBeInTheDocument();
  });

  it("keeps the sample data label on the run page", async () => {
    serve(makeRun({ test_cases: parseRecords(SAMPLE_RECORDS[0]).cases }));
    render(<RunWorkspace runId={1} />);
    expect(await screen.findByText("Sample data")).toBeInTheDocument();
  });

  it("can be changed otherwise", async () => {
    serve(makeRun({ status: "completed" }));
    render(<RunWorkspace runId={1} />);
    expect(await screen.findByLabelText("new test case stdin")).toBeEnabled();
  });
});

describe("rule lines", () => {
  const rule = (cobol_lines: number[], extra = {}) => ({ id: "R", description: "d", cobol_lines, ...extra });
  it("lists pipeline lines and keeps documented [start, end] ranges", () => {
    const pipeline = { condition: "c" };
    expect(ruleLines(rule([5, 9, 20], pipeline))).toBe("5, 9, 20");
    expect(ruleLines(rule([5, 6, 7, 20], pipeline))).toBe("5–7, 20");
    expect(ruleLines(rule([14, 18], pipeline))).toBe("14, 18");
    expect(ruleLines(rule([14, 18]))).toBe("14–18");
    expect(ruleLines(rule([15, 15]))).toBe("15");
    expect(ruleLines(rule([]))).toBe("—");
    render(<RulesPanel rules={[rule([5, 9, 20], pipeline)]} />);
    expect(screen.getByText("5, 9, 20")).toBeInTheDocument();
  });
});

describe("explanations", () => {
  it("explains why a run has not started", () => {
    expect(situation(makeRun({ test_cases: null }), false)).toMatchObject({ explain: expect.stringMatching(/no test cases/), next: "copy" });
    expect(situation(makeRun(), false).explain).toMatch(/no verification pipeline configured/);
    expect(situation(makeRun({ progress: progress("queued") }), true).title).toBe("Not started");
  });

  it("explains failures and keeps the technical detail", () => {
    const failed = (stage: string, message: string, over = {}) => situation(makeRun({ status: "failed", progress: progress(stage, message), ...over }), false);
    expect(failed("comparing", "Pipeline stopped (BudgetExceeded).")).toMatchObject({
      title: "Run failed while: Comparing COBOL and Python outputs", explain: expect.stringMatching(/limits/),
      technical: "Pipeline stopped (BudgetExceeded).", next: "edit" });
    expect(failed("starting", "Interrupted by a backend restart; no results were published.").explain).toMatch(/restart/);
    const broken = { ...sampleEvidence.verification!, cases: [{ ...sampleEvidence.verification!.cases[0], verdict: "infra_error" }] };
    expect(failed("incomplete", "Human review required", { verification: broken, python_source: null })).toMatchObject(
      { explain: expect.stringMatching(/Docker/), next: "copy" });
  });

  it("names stages in plain words, including unknown ones", () => {
    expect(stageLabel("mutation_testing")).toBe("Testing how strong the test cases are");
    expect(stageLabel("custom_step")).toBe("Custom step");
  });
});
