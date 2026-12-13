import { describe, expect, it } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "../App";
import type { Review } from "../api/types";
import { currentDecision, mappingCoverage, parseFailure, pipelineStages, ruleMappings } from "../lib/evidence";
import { EXAMPLE } from "../lib/example";
import { Home } from "../pages/Home";
import { EvidenceHost, WorkspaceHost } from "./host";
import { mockFetch } from "./fetchMock";
import { makeRun } from "./fixtures";
import { completedRun, evidence, mutation, rules, verification, view } from "./realistic";

const review = (over: Partial<Review> = {}): Review => ({
  id: 1, run_id: 4, reviewer: "Dana", decision: "approve", comment: "", target: "candidate", created_at: "2026-12-13T10:00:00Z", ...over,
});
const progress = (stage: string, message = "") => ({ stage, completed: null, total: null, message, updated_at: null });

/** Serves run 4 (or a replacement) with the endpoints both pages use. */
function serveRun(run = completedRun(), v = view(), reviews: Review[] = [], more: Record<string, unknown> = {}) {
  return mockFetch({
    "GET /api/health": { status: "ok", docker: { available: true, detail: "" } },
    "GET /api/runs": [run],
    [`GET /api/runs/${run.id}`]: run, [`GET /api/runs/${run.id}/reviews`]: reviews, [`GET /api/runs/${run.id}/evidence`]: v,
    [`GET /api/runs/${run.id}/progress`]: { run_id: run.id, status: run.status, progress: run.progress }, ...more,
  });
}

describe("Home: new modernization form", () => {
  it("needs a run name and COBOL source, and says what is missing", async () => {
    mockFetch({ "GET /api/runs": [] });
    const u = userEvent.setup();
    render(<Home navigate={() => {}} />);
    expect(screen.getByText("Create Run")).toBeDisabled();
    expect(screen.getByText("Needs a run name and COBOL source.")).toBeInTheDocument();
    await u.type(screen.getByLabelText("run name"), "x");
    await u.type(screen.getByLabelText("cobol source"), "PROGRAM");
    expect(screen.getByText("Create Run")).toBeEnabled();
  });

  it("loads the shipped example with the approved 10-case suite, IDs and rule associations intact", async () => {
    const calls = mockFetch({ "GET /api/runs": [], "POST /api/runs": makeRun({ id: 9 }) });
    let nav = "";
    const u = userEvent.setup();
    render(<Home navigate={(h) => { nav = h; }} />);
    await u.click(screen.getByText("Use example data"));
    expect(screen.getByLabelText("run name")).toHaveValue(EXAMPLE.name);
    expect(screen.getByLabelText("test case count")).toHaveTextContent("10 cases");
    expect(within(screen.getByLabelText("selected source")).getByText("loan_processing.cbl")).toBeInTheDocument();
    expect(screen.getByText("EXAMPLE DATA")).toBeInTheDocument();
    await u.click(screen.getByText("Create Run"));
    await waitFor(() => expect(nav).toBe("#/runs/9"));
    const body = calls.find((c) => c.method === "POST")!.body as { cobol_source: string; test_cases: { id: string; origin: string; rule_ids: string[] }[] };
    expect(body.cobol_source).toBe(EXAMPLE.cobol);
    expect(body.test_cases).toEqual(EXAMPLE.cases);
    expect(body.test_cases.map((c) => c.id)).toEqual(Array.from({ length: 10 }, (_, i) => `T-${String(i + 1).padStart(3, "0")}`));
    expect(body.test_cases.every((c) => c.origin === "initial" && c.rule_ids.length > 0)).toBe(true);
  });

  it("falls back to plain TC numbering once the example records are edited", async () => {
    const calls = mockFetch({ "GET /api/runs": [], "POST /api/runs": makeRun({ id: 9 }) });
    const u = userEvent.setup();
    render(<Home navigate={() => {}} />);
    await u.click(screen.getByText("Use example data"));
    await u.type(screen.getByLabelText("test records"), "\nZ1|1.00|1.00|1");
    expect(screen.getByLabelText("test case count")).toHaveTextContent("11 cases");
    await u.click(screen.getByText("Create Run"));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    const body = calls.find((c) => c.method === "POST")!.body as { test_cases: { id: string }[] };
    expect(body.test_cases[0].id).toBe("TC1");
  });

  it("shows the real file name and size, and removes the source", async () => {
    mockFetch({ "GET /api/runs": [] });
    const u = userEvent.setup();
    render(<Home navigate={() => {}} />);
    const file = new File(["IDENTIFICATION DIVISION."], "payroll.cbl", { type: "text/plain" });
    await u.upload(screen.getByLabelText("upload cobol"), file);
    const box = await screen.findByLabelText("selected source");
    expect(box).toHaveTextContent("payroll.cbl");
    expect(box).toHaveTextContent("24 B");
    expect(screen.getByLabelText("run name")).toHaveValue("payroll");
    await u.click(screen.getByRole("button", { name: "Remove source" }));
    expect(screen.queryByLabelText("selected source")).not.toBeInTheDocument();
  });

  it("submits once even when the button is clicked twice", async () => {
    const calls = mockFetch({ "GET /api/runs": [], "POST /api/runs": makeRun({ id: 3 }) });
    const u = userEvent.setup();
    render(<Home navigate={() => {}} />);
    await u.type(screen.getByLabelText("run name"), "x");
    await u.type(screen.getByLabelText("cobol source"), "P");
    await u.dblClick(screen.getByText("Create Run"));
    await waitFor(() => expect(calls.filter((c) => c.method === "POST")).toHaveLength(1));
  });

  it("keeps the form and explains an API error", async () => {
    mockFetch({ "GET /api/runs": [], "POST /api/runs": () => ({ status: 422, json: { detail: "cobol_source is too large" } }) });
    const u = userEvent.setup();
    render(<Home navigate={() => {}} />);
    await u.type(screen.getByLabelText("run name"), "x");
    await u.type(screen.getByLabelText("cobol source"), "P");
    await u.click(screen.getByText("Create Run"));
    expect(await screen.findByRole("alert")).toHaveTextContent("The run was not created: cobol_source is too large");
    expect(screen.getByLabelText("run name")).toHaveValue("x");
  });

  it("lists existing runs in an integrated history panel", async () => {
    mockFetch({ "GET /api/runs": [completedRun()] });
    render(<Home navigate={() => {}} />);
    const table = await screen.findByRole("table", { name: "runs" });
    expect(within(table).getByRole("link", { name: "Loan Processing — real run" })).toHaveAttribute("href", "#/runs/4");
  });
});

describe("navigation between the three pages", () => {
  it("moves Home -> New Modernization -> Workspace -> Evidence -> back", async () => {
    window.location.hash = "#/";
    serveRun();
    const u = userEvent.setup();
    render(<App />);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/Modernize code\.\s*Preserve behaviour\./i);
    expect(await screen.findByText("Docker: Connected")).toBeInTheDocument();
    await u.click(screen.getByRole("link", { name: "New Modernization" }));
    expect(window.location.hash).toBe("#/new");

    window.location.hash = "#/runs/4";
    expect(await screen.findByRole("heading", { name: /Loan Processing — real run/ })).toBeInTheDocument();
    expect(screen.getByText(/MODERNIZATION WORKSPACE/)).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: /Inspect Evidence/ }));
    expect(window.location.hash).toBe("#/runs/4/evidence");
    expect(await screen.findByRole("heading", { name: "Inspect Evidence" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Back to Run/ })).toHaveAttribute("href", "#/runs/4");
  });

  it("opens run history from the sidebar and closes it with Escape", async () => {
    window.location.hash = "#/";
    serveRun();
    const u = userEvent.setup();
    render(<App />);
    await u.click(screen.getByRole("button", { name: "Runs" }));
    const dialog = await screen.findByRole("dialog", { name: "Run history" });
    expect(await within(dialog).findByText("Loan Processing — real run")).toBeInTheDocument();
    await u.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("reports an unreachable backend in the header", async () => {
    window.location.hash = "#/";
    mockFetch({});
    render(<App />);
    expect(await screen.findByText("Backend offline")).toBeInTheDocument();
  });

  it("only shows Docker as connected when health says so", async () => {
    window.location.hash = "#/";
    mockFetch({ "GET /api/health": { status: "ok", docker: { available: false, detail: "daemon down" } }, "GET /api/runs": [] });
    render(<App />);
    expect(await screen.findByText("Docker unavailable")).toBeInTheDocument();
  });

  it("lists only the resources a run really has, and opens one", async () => {
    window.location.hash = "#/runs/4";
    serveRun();
    const u = userEvent.setup();
    render(<App />);
    await screen.findByRole("heading", { name: /Loan Processing — real run/ });
    expect(screen.getByRole("button", { name: /Generated tests \(0\)/ })).toBeDisabled();
    await u.click(screen.getByRole("button", { name: /Initial tests \(10\)/ }));
    const dialog = await screen.findByRole("dialog", { name: "Initial tests" });
    expect(within(dialog).getByText("T-010")).toBeInTheDocument();
  });
});

describe("pipeline lifecycle", () => {
  const stateOf = (run: Parameters<typeof pipelineStages>[0], reviews: Review[] = []) => pipelineStages(run, reviews).map((s) => s.state);

  it("a completed run with evidence awaits review and never approves itself", () => {
    expect(stateOf(completedRun())).toEqual(["completed", "completed", "completed", "awaiting"]);
  });

  it("completion needs evidence: no verification report means stage 2 is not complete", () => {
    const run = completedRun({ evidence: null, verification: null, mutation: null });
    expect(stateOf(run)).toEqual(["completed", "pending", "pending", "awaiting"]);
  });

  it("a recorded decision is reflected, and an input change resets it", () => {
    expect(stateOf(completedRun(), [review()])[3]).toBe("completed");
    expect(stateOf(completedRun(), [review({ decision: "reject" })])[3]).toBe("failed");
    expect(stateOf(completedRun(), [review(), review({ id: 2, decision: "needs_changes", target: "system:inputs-changed" })])[3]).toBe("awaiting");
    expect(currentDecision([review(), review({ id: 2, decision: "needs_changes", target: "system:inputs-changed" })])).toBeNull();
  });

  it("running and pending runs are derived from progress, not simulated", () => {
    const base = completedRun({ evidence: null, verification: null, mutation: null, python_source: null });
    expect(stateOf({ ...base, status: "running", progress: progress("translating") })).toEqual(["running", "pending", "pending", "pending"]);
    expect(stateOf({ ...base, status: "pending", progress: progress("queued") })).toEqual(["pending", "pending", "pending", "pending"]);
    const comparing = completedRun({ status: "running", evidence: null, verification: null, mutation: null, progress: progress("comparing") });
    expect(stateOf(comparing)).toEqual(["completed", "running", "pending", "pending"]);
  });

  it("a failed translation marks stage 1 failed and leaves the rest pending", () => {
    const failed = completedRun({ status: "failed", python_source: null, evidence: null, verification: null, mutation: null,
      progress: progress("translating", "Pipeline stopped (IntelligenceError: transient).") });
    expect(stateOf(failed)).toEqual(["failed", "pending", "pending", "pending"]);
  });

  it("explains a transient provider failure without raw provider text, keeping the code in details", async () => {
    const failed = completedRun({ id: 3, status: "failed", python_source: null, evidence: null, verification: null, mutation: null, business_rules: null,
      progress: progress("translating", "Pipeline stopped (IntelligenceError: transient).") });
    expect(parseFailure(failed)).toMatchObject({ code: "transient" });
    serveRun(failed, view({ evidence: null, verification: null, mutation: null, status: "failed", candidate_sha256: null }));
    render(<WorkspaceHost runId={3} />);
    expect(await screen.findByText(/AI provider was temporarily unavailable/)).toBeInTheDocument();
    expect(screen.getByText(/No Python candidate exists/)).toBeInTheDocument();
    expect(screen.getByText("No Python candidate", { selector: "b" })).toBeInTheDocument();
    const details = screen.getByText("Details").closest("details")!;
    expect(details).toHaveTextContent("IntelligenceError: transient");
    expect(screen.getByText("Edit candidate")).toBeDisabled();
  });

  it.each([
    ["quota", /usage limit/], ["configuration", /not configured/], ["token_overrun", /token budget/], ["candidate_syntax", /did not parse/],
    ["surprise", /does not recognise/],
  ])("explains the %s code", (code, text) => {
    const run = makeRun({ status: "failed", progress: progress("translating", `Pipeline stopped (IntelligenceError: ${code}).`) });
    expect(parseFailure(run)?.explanation).toMatch(text);
  });
});

describe("evidence metrics and rule mapping", () => {
  it("derives the four metrics from the API data", async () => {
    serveRun();
    render(<EvidenceHost runId={4} />);
    expect(await screen.findByRole("group", { name: "Verification" })).toHaveTextContent("10 / 10");
    expect(screen.getByRole("group", { name: "Mutation Score" })).toHaveTextContent("33.3%");
    expect(screen.getByRole("group", { name: "Mutation Score" })).toHaveTextContent("2 killed / 6 total");
    expect(screen.getByRole("group", { name: "Generated Tests" })).toHaveTextContent("0");
    expect(screen.getByRole("group", { name: "Generated Tests" })).toHaveTextContent("No new tests generated");
    expect(screen.getByRole("group", { name: "Rule Mapping" })).toHaveTextContent("2 / 6");
  });

  it("changes with the data: other counts, no mutation report -> not evaluated", async () => {
    const run = completedRun({
      evidence: evidence({ verification: verification({ matched: 8, mismatched: 2 }), mutation: null }) as never,
      verification: verification({ matched: 8, mismatched: 2 }) as never, mutation: null,
      business_rules: rules().map((r) => ({ ...r, python_lines: [1] })),
    });
    serveRun(run, view());
    render(<EvidenceHost runId={4} />);
    expect(await screen.findByRole("group", { name: "Verification" })).toHaveTextContent("8 / 10");
    expect(screen.getByRole("group", { name: "Mutation Score" })).toHaveTextContent("Not evaluated");
    expect(screen.getByRole("group", { name: "Rule Mapping" })).toHaveTextContent("6 / 6");
  });

  it("distinguishes mapped from unmapped rules and never invents Python lines", () => {
    const m = ruleMappings(rules());
    expect(m.filter((x) => x.mapped).map((x) => x.rule.id)).toEqual(["R-001", "R-006"]);
    expect(m.find((x) => x.rule.id === "R-003")!.pythonLines).toEqual([]);
    expect(mappingCoverage(rules())).toEqual({ mapped: 2, total: 6 });
    expect(mappingCoverage(null)).toEqual({ mapped: 0, total: 0 });
  });

  it("selecting a mapped rule reveals its code locations; an unmapped one says so", async () => {
    serveRun();
    const u = userEvent.setup();
    render(<WorkspaceHost runId={4} />);
    await screen.findByRole("group", { name: "business rules" });
    await u.click(screen.getByRole("button", { name: "R-001" }));
    expect(screen.getByText(/Python 17, 31/)).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: /R-003/ }));
    expect(screen.getByText("No Python mapping available for this rule.")).toBeInTheDocument();
  });

  it("the evidence page lists every rule with its mapping state", async () => {
    serveRun();
    render(<EvidenceHost runId={4} />);
    const map = await screen.findByLabelText("business rule mapping");
    expect(within(map).getAllByLabelText("mapped")).toHaveLength(2);
    expect(within(map).getAllByLabelText("unmapped")).toHaveLength(4);
    expect(within(map).getAllByText("No Python mapping")).toHaveLength(4);
  });

  it("shows an empty generated-test state with the reason, never a guessed test", async () => {
    serveRun();
    const u = userEvent.setup();
    render(<EvidenceHost runId={4} />);
    await u.click(await screen.findByRole("tab", { name: /Generated Tests/ }));
    expect(screen.getByText("No generated tests")).toBeInTheDocument();
    expect(screen.getByText(/source-linked rule association/)).toBeInTheDocument();
  });

  it("the workspace gap list shows why survivors have no generated test", async () => {
    serveRun();
    render(<WorkspaceHost runId={4} />);
    expect(await screen.findByText(/4 surviving mutants/)).toBeInTheDocument();
    expect(screen.getByText(/missing source-linked rule context; no guessed test/)).toBeInTheDocument();
    expect(screen.getAllByText("NO RULE ASSOCIATION")).toHaveLength(4);
  });

  it("mutation analysis shows operators, killers and the score", async () => {
    serveRun();
    const u = userEvent.setup();
    render(<EvidenceHost runId={4} />);
    await u.click(await screen.findByRole("tab", { name: "Mutation Analysis" }));
    const table = screen.getByRole("table", { name: "mutants" });
    expect(within(table).getAllByText("comparison_boundary")).toHaveLength(6);
    expect(screen.getByText("33.3%")).toBeInTheDocument();
  });

  it("tabs are keyboard operable", async () => {
    serveRun();
    const u = userEvent.setup();
    render(<WorkspaceHost runId={4} />);
    const first = await screen.findByRole("tab", { name: /Verification Gaps/ });
    first.focus();
    await u.keyboard("{ArrowRight}");
    expect(screen.getByRole("tab", { name: /Test Results/ })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tab", { name: /Test Results/ })).toHaveFocus();
  });
});

describe("review panel", () => {
  it("enables Accept, Edit and Reject for a verified run and records Accept through the API", async () => {
    const calls = serveRun(completedRun(), view(), [], { "POST /api/runs/4/reviews": () => ({ status: 201, json: review() }) });
    const u = userEvent.setup();
    render(<EvidenceHost runId={4} />);
    const accept = await screen.findByRole("button", { name: "Accept" });
    expect(accept).toBeEnabled();
    expect(screen.getByRole("button", { name: "Edit" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Reject" })).toBeEnabled();
    await u.click(accept);
    expect(await screen.findByRole("alert")).toHaveTextContent("Enter reviewer name"); // never approves anonymously
    await u.type(screen.getByLabelText("reviewer"), "Dana");
    await u.click(accept);
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ reviewer: "Dana", decision: "approve", comment: "", target: "candidate" });
  });

  it("Reject needs a comment and posts a reject decision", async () => {
    const calls = serveRun(completedRun(), view(), [], { "POST /api/runs/4/reviews": () => ({ status: 201, json: review({ decision: "reject" }) }) });
    const u = userEvent.setup();
    render(<EvidenceHost runId={4} />);
    await u.type(await screen.findByLabelText("reviewer"), "Dana");
    await u.click(screen.getByRole("button", { name: "Reject" }));
    expect(screen.getByRole("alert")).toHaveTextContent("A rejection needs a comment");
    await u.type(screen.getByLabelText("comment"), "survivors are unacceptable");
    await u.click(screen.getByRole("button", { name: "Reject" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.method === "POST")!.body).toMatchObject({ decision: "reject", comment: "survivors are unacceptable" });
  });

  it("Edit returns to the workspace with the candidate editor enabled", async () => {
    serveRun();
    let nav = "";
    const u = userEvent.setup();
    render(<EvidenceHost runId={4} navigate={(h) => { nav = h; }} />);
    await u.click(await screen.findByRole("button", { name: "Edit" }));
    expect(nav).toBe("#/runs/4?edit=1");
  });

  it("shows the persisted decision and history, and disables repeating it", async () => {
    serveRun(completedRun(), view(), [review({ comment: "ok" })]);
    render(<EvidenceHost runId={4} />);
    expect(await screen.findByText(/Current decision:/)).toHaveTextContent("Accepted by Dana");
    expect(screen.getByRole("button", { name: "Accept" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Reject" })).toBeEnabled();
    expect(screen.getByText(/Review history/)).toBeInTheDocument();
  });

  it("disables Accept with the reason for stale evidence", async () => {
    serveRun(completedRun(), view({ stale: true, stale_reasons: ["produced for a different candidate"] }));
    render(<EvidenceHost runId={4} />);
    expect(await screen.findByRole("button", { name: "Accept" })).toBeDisabled();
    expect(screen.getByText(/Accept unavailable: the evidence is for a different candidate/)).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Evidence is stale");
  });

  it("locks every decision while the run is in progress", async () => {
    const run = completedRun({ status: "running", progress: progress("mutation_testing") });
    serveRun(run, view({ status: "running" }));
    render(<EvidenceHost runId={4} />);
    expect(await screen.findByRole("button", { name: "Accept" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Reject" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Edit" })).toBeDisabled();
    expect(screen.getByText(/Decisions unavailable: the run is still in progress/)).toBeInTheDocument();
  });

  it("uses the required outcome wording and shows the equivalence caveat and unresolved items before deciding", async () => {
    serveRun();
    render(<EvidenceHost runId={4} />);
    const panel = await screen.findByLabelText("human review");
    expect(within(panel).getAllByText(/All executed tests matched/).length).toBeGreaterThan(0);
    expect(within(panel).queryByText("Behaviour Preserved")).not.toBeInTheDocument();
    expect(within(panel).getByText(/do not establish complete behavioural equivalence/)).toBeInTheDocument();
    expect(within(panel).getByText(/4 surviving mutants/)).toBeInTheDocument();
    expect(within(panel).getByText(/4 of 6 business rules have no Python mapping/)).toBeInTheDocument();
    expect(within(panel).getByText(/Unsupported constructs: FUNCTION TEST-NUMVAL/)).toBeInTheDocument();
  });

  it("failed runs are shown as incomplete evidence", async () => {
    const failed = completedRun({ status: "failed", evidence: null, verification: null, mutation: null, python_source: null,
      progress: progress("translating", "Pipeline stopped (IntelligenceError: transient).") });
    serveRun(failed, view({ evidence: null, verification: null, mutation: null, candidate_sha256: null, status: "failed" }));
    render(<EvidenceHost runId={4} />);
    expect(await screen.findByText("This run failed")).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Verification" })).toHaveTextContent("Not evaluated");
    expect(screen.getByRole("button", { name: "Accept" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Edit" })).toBeDisabled(); // nothing to edit without a candidate
  });
});

describe("evidence export and honesty about provenance", () => {
  it("offers the JSON export on both pages", async () => {
    serveRun();
    const { unmount } = render(<EvidenceHost runId={4} />);
    expect(await screen.findByRole("link", { name: /Export Evidence/ })).toHaveAttribute("href", "/api/runs/4/export");
    unmount();
    render(<WorkspaceHost runId={4} />);
    expect(await screen.findByRole("link", { name: /Export report/ })).toHaveAttribute("download");
  });

  it("does not claim a model; shows the elapsed time only from stored timestamps", async () => {
    serveRun();
    render(<EvidenceHost runId={4} />);
    const summary = await screen.findByLabelText("run summary");
    expect(summary).toHaveTextContent("82.0 s"); // 09:33:49 -> 09:35:11
    expect(summary).toHaveTextContent("DOCKER");
    expect(summary).not.toHaveTextContent(/gemini/i);
    expect(summary).toHaveTextContent("Awaiting review");
  });

  it("mock evidence is labelled as mock, not real execution", async () => {
    const mockRun = completedRun({ evidence: evidence({ execution_mode: "mock", verification: verification({ execution_mode: "mock" }) }) as never,
      verification: verification({ execution_mode: "mock" }) as never });
    serveRun(mockRun, view({ execution_modes: ["mock"] }));
    render(<EvidenceHost runId={4} />);
    expect(await screen.findByText("Mock results")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Accept mock result" })).toBeInTheDocument();
  });

  it("sample dashboards stay labelled as sample data", async () => {
    window.location.hash = "#/sample";
    mockFetch({ "GET /api/health": { status: "ok", docker: { available: true, detail: "" } } });
    render(<App />);
    expect((await screen.findAllByText(/SAMPLE DATA/)).length).toBeGreaterThan(0);
  });
});

describe("mutation fixtures are internally consistent", () => {
  it("score equals killed / total", () => {
    const m = mutation();
    expect(m.score).toBeCloseTo(m.killed / m.total);
  });
});
