import { readdirSync, readFileSync } from "node:fs";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { parseRoute } from "../nav";
import { BUNDLE } from "./bundle.test";
import { mockFetch } from "./fetchMock";

const side = (stdout: string) => ({ test_case_id: "T1", status: "ok", exit_code: 0, stdout, stderr: "", output_files: {}, duration_ms: 3,
  truncated: false, execution_mode: "docker", image_id: "sha256:abc", runtime_version: "Python 3.12" });

function data({ verdict = "match", mode = "docker", eligible = true, completeness = {} as object | null, python = "print(1)\n" } = {}) {
  const matched = verdict === "match" ? 1 : 0;
  const verification = { schema_version: "1", execution_mode: mode, total: 1, matched, mismatched: 0, errored: 1 - matched,
    cases: [{ test_case_id: "T1", origin: "manual", verdict, cobol: side("1\n"), python: side("1\n"), diffs: [], normalizations_applied: [] }] };
  const mutation = { schema_version: "1", execution_mode: mode, total: 2, killed: 2, survived: 0, timeout: 0, invalid: 0, score: 1, mutants: [],
    completeness: completeness && { complete: true, limit_reached: false, planned: 2, evaluated: 2, killed: 2, survived: 0, timeout: 0, invalid: 0,
      inconclusive: 0, untested: 0, not_rescored: 0, score_denominator: 2, ...completeness } };
  const trust = { server_generated: true, approval_eligible: eligible, approval_blockers: eligible ? [] : ["Results were simulated or mocked."], evidence_revision: "rev1" };
  const run = { id: 1, name: "demo", status: "completed", created_at: "2026-12-27T10:00:00+00:00", cobol_source: "IDENTIFICATION DIVISION.\n",
    python_source: python, business_rules: [{ id: "R-1", description: "a rule", cobol_lines: [1] }], test_cases: [{ id: "T1", stdin: "1\n" }],
    unsupported_constructs: null, verification, mutation, evidence: null, progress: null, trust, source_map: null,
    source_files: [{ path: "program.cbl", language: "cobol", role: "entry_point", sha256: "c" }] };
  const view = { run_id: 1, status: "completed", candidate_sha256: "cand", evidence: null, verification, mutation, execution_modes: [mode],
    stale: false, stale_reasons: [], trust };
  return { run, view };
}

function backend(options: Parameters<typeof data>[0] = {}, extra: Record<string, unknown> = {}) {
  const { run, view } = data(options);
  return mockFetch({
    "GET /api/health": { status: "ok", docker: { available: true, detail: "ok" } },
    "GET /api/runs/1": run, "GET /api/runs/1/evidence": view, "GET /api/runs/1/reviews": [],
    "GET /api/runs/1/export": { latest_human_decision: null }, "GET /api/runs/1/repair-proposals": [],
    "GET /api/runs/1/versions": { run_id: 1, current_version: 1, current_candidate_sha256: "cand",
      versions: [{ version: 1, candidate_sha256: "cand", origin: "supplied", created_at: run.created_at, python_source: run.python_source }] },
    "GET /api/runs/1/ai-usage": { run_id: 1, calls: [] },
    "GET /api/runs/1/rules": { run_id: 1, rules: [] }, "GET /api/runs/1/extracted-rules": { rules: [], limitations: [] },
    ...extra,
  });
}

const open = (hash: string) => { window.location.hash = hash; return render(<App />); };
const accept = async () => { const b = await screen.findByRole("button", { name: /^Accept$/ }); return b as HTMLButtonElement; };

beforeEach(() => { localStorage.clear(); localStorage.setItem("vs.reviewer", "Ada"); });

describe("approval", () => {
  it("sends the hash and evidence revision that were on screen, once, however often it is clicked", async () => {
    const calls = backend({}, { "POST /api/runs/1/reviews": { id: 1 } });
    open("#/review?run=1");
    const button = await accept();
    await waitFor(() => expect(button).toBeEnabled());
    fireEvent.click(button);
    fireEvent.click(button);
    await screen.findByText(/Approval recorded/);
    const posts = calls.filter((c) => c.method === "POST");
    expect(posts).toHaveLength(1);
    expect(posts[0].body).toEqual({ reviewer: "Ada", decision: "approve", comment: "", expected_candidate_sha256: "cand", expected_evidence_revision: "rev1" });
  });

  it("is unavailable, with the server's reasons, when the evidence is not eligible", async () => {
    backend({ eligible: false, mode: "mock" });
    open("#/review?run=1");
    expect(await accept()).toBeDisabled();
    expect(screen.getByText("Results were simulated or mocked.")).toBeInTheDocument();
    expect(screen.queryByText(/cases match/)).not.toBeInTheDocument();
    expect(screen.getByText("Mock results, nothing was executed")).toBeInTheDocument();
  });

  it("shows a stale refusal and does not retry it", async () => {
    const calls = backend({}, { "POST /api/runs/1/reviews": () => ({ status: 409, json: { detail: "stale: the evidence changed" } }) });
    open("#/review?run=1");
    const button = await accept();
    await waitFor(() => expect(button).toBeEnabled());
    fireEvent.click(button);
    expect(await screen.findByText(/Review failed: stale: the evidence changed/)).toBeInTheDocument();
    expect(calls.filter((c) => c.method === "POST")).toHaveLength(1);
  });

  it("uses the server's current decision, not the newest review row", async () => {
    backend({}, { "GET /api/runs/1/reviews": [{ id: 1, run_id: 1, reviewer: "Ada", decision: "approve", comment: "", target: null, created_at: "2026-12-27T10:00:00Z" }] });
    open("#/review?run=1");
    await accept();
    expect(screen.getByText("Awaiting review")).toBeInTheDocument();
  });
});

describe("results are not overstated", () => {
  it("shows an unavailable verdict as unconfirmed", async () => {
    backend({ verdict: "unavailable", eligible: false });
    open("#/assurance?run=1");
    expect(await screen.findAllByText("Unconfirmed")).not.toHaveLength(0);
    expect(screen.getByText("1 of 1 cases unconfirmed")).toBeInTheDocument();
  });

  it("says a rule with no linked case has none, rather than that it passed", async () => {
    backend();
    open("#/assurance?run=1");
    expect(await screen.findByText("No linked cases")).toBeInTheDocument();
  });

  it.each([["partial", { complete: false, untested: 1, planned: 3 }, /PARTIAL analysis/], ["unrecorded", null, /completeness not recorded/]])(
    "labels %s mutation analysis", async (_, completeness, text) => {
      backend({ completeness });
      open("#/assurance?run=1");
      expect(await screen.findByText(text)).toBeInTheDocument();
    });

  it("does not turn unavailable AI usage into zero", async () => {
    backend();
    open("#/overview?run=1");
    expect(await screen.findByText(/Usage is unavailable/)).toHaveTextContent("not zero");
  });

  it("says when the backend cannot be reached", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("offline"); }));
    open("#/workspace?run=1");
    expect(await screen.findByText(/This run could not be loaded: the backend could not be reached/)).toBeInTheDocument();
  });
});

describe("editing and verification", () => {
  it("saves a module edit as the whole candidate, naming the version it started from", async () => {
    const calls = backend({ python: BUNDLE }, { "POST /api/runs/1/candidate": { run: {}, reverification: "queued" } });
    open("#/workspace?run=1");
    await screen.findByRole("combobox", { name: "Python module" });
    const [, python] = screen.getAllByTestId("monaco") as HTMLTextAreaElement[];
    fireEvent.change(python, { target: { value: "from tax import rate\nprint(rate() + 1)\n\n" } });
    expect(screen.getByRole("button", { name: "Run Verification" })).toBeDisabled();
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Save candidate" })); });
    expect(calls.find((c) => c.method === "POST")!.body).toEqual(
      { python_source: BUNDLE.replace("print(rate())", "print(rate() + 1)"), editor: "Ada", expected_candidate_sha256: "cand" });
  });

  it("re-verifies the candidate the reviewer is looking at", async () => {
    const calls = backend({}, { "POST /api/runs/1/reverify": { run_id: 1, candidate_sha256: "cand", reverification: "queued" } });
    open("#/runs/1/evidence");
    const button = await screen.findByRole("button", { name: "Run Verification" });
    await waitFor(() => expect(button).toBeEnabled());
    fireEvent.click(button);
    await screen.findByText("Verification queued.");
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ expected_candidate_sha256: "cand" });
  });

  it("does not start a run without a test case", async () => {
    const calls = mockFetch({ "GET /api/projects": [], "GET /api/runs": [] });
    open("#/projects");
    fireEvent.click(await screen.findByRole("button", { name: "Single COBOL program" }));
    const form = screen.getByRole("form", { name: "Start modernization" });
    fireEvent.change(within(form).getByLabelText("COBOL source"), { target: { value: "X" } });
    fireEvent.click(within(form).getByRole("button", { name: "Start modernization" }));
    expect(await within(form).findByRole("alert")).toHaveTextContent("Add at least one test case");
    expect(calls.filter((c) => c.method === "POST")).toHaveLength(0);
  });
});

describe("reviewer safety", () => {
  const approved = { "GET /api/runs/1/reviews": [{ id: 1, run_id: 1, reviewer: "Ada", decision: "approve", comment: "", target: null, created_at: "2026-12-27T10:00:00Z" }] };

  it("does not show a retired approval as a completed stage", async () => {
    backend({}, approved);
    open("#/workspace?run=1");
    expect(await screen.findByText("Review & Approve: awaiting")).toBeInTheDocument();
  });

  it("shows stale evidence as stale", async () => {
    const { view } = data();
    backend({}, { "GET /api/runs/1/evidence": { ...view, stale: true, stale_reasons: ["the candidate changed"] } });
    open("#/workspace?run=1");
    expect(await screen.findByText("Evidence stale")).toBeInTheDocument();
    expect(screen.getByText("Evidence is stale.")).toBeInTheDocument();
  });

  it("shows a 422 on approve", async () => {
    backend({}, { "POST /api/runs/1/reviews": () => ({ status: 422, json: { detail: "expected_evidence_revision is required" } }) });
    open("#/review?run=1");
    const button = await accept();
    await waitFor(() => expect(button).toBeEnabled());
    fireEvent.click(button);
    expect(await screen.findByText(/Review failed: expected_evidence_revision is required/)).toBeInTheDocument();
  });

  it("keeps an unsaved edit when the run is reloaded", async () => {
    backend({}, { "POST /api/runs/1/reverify": { reverification: "queued" } });
    open("#/workspace?run=1");
    await screen.findByRole("combobox", { name: "Python module" });
    const python = () => (screen.getAllByTestId("monaco") as HTMLTextAreaElement[])[1];
    fireEvent.change(python(), { target: { value: "print(2)\n" } });
    window.location.hash = "#/review?run=1";
    await screen.findByRole("button", { name: /^Accept$/ });
    window.location.hash = "#/workspace?run=1";
    await screen.findByRole("combobox", { name: "Python module" });
    expect(python().value).toBe("print(2)\n");
  });

  it("applies a repair to the candidate on screen", async () => {
    const calls = backend({ verdict: "mismatch", eligible: false }, {
      "GET /api/runs/1/repair-proposals": [{ id: 4, status: "proposed", attempt: 1, base_sha256: "cand", reason: "fix", uncertainties: [], diff: "-a\n+b", error_code: null }],
      "POST /api/runs/1/repair-proposals/4/apply": {},
    });
    open("#/workspace?run=1");
    fireEvent.click(await screen.findByRole("button", { name: "Apply Patch" }));
    await screen.findAllByText("Repair applied as a new version.");
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ editor: "Ada", expected_candidate_sha256: "cand" });
  });

  it("explains a failed translation", async () => {
    const { run } = data();
    backend({}, { "GET /api/runs/1": { ...run, status: "failed", progress: { stage: "incomplete", message: "Pipeline stopped (IntelligenceError: quota)" } } });
    open("#/overview?run=1");
    expect(await screen.findByText(/usage limit was reached/)).toBeInTheDocument();
  });

  it("shows the issue count on the Assurance tab", async () => {
    backend({ verdict: "mismatch", eligible: false });
    open("#/workspace?run=1");
    expect(await screen.findByText("1 Issues")).toBeInTheDocument();
  });
});

describe("live screens", () => {
  it("keeps the old links working", () => {
    expect(parseRoute("#/runs/7")).toEqual({ path: "/workspace", run: 7, project: null });
    expect(parseRoute("#/runs/7/evidence")).toEqual({ path: "/assurance", run: 7, project: null });
  });

  it("import no sample or simulated data", () => {
    const live = ["pages", "ide", "state", "ui", "lib"].flatMap((dir) => readdirSync(`src/${dir}`).map((f) => `src/${dir}/${f}`))
      .filter((f) => !f.endsWith("Landing.tsx"));
    for (const file of live) expect(readFileSync(file, "utf8"), file).not.toMatch(/data\/sample|engine\/sim|landing\/demo/);
  });
});
