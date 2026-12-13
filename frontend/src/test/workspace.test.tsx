import { describe, expect, it } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { POLL_MS } from "../pages/RunWorkspace";
import { Home } from "../pages/Home";
import { WorkspaceHost } from "./host";
import { mockFetch } from "./fetchMock";
import { evidenceView, makeRun } from "./fixtures";

describe("RunWorkspace (mocked API)", () => {
  it("saving an edited candidate calls the candidate endpoint and reports that no pipeline is registered", async () => {
    const calls = mockFetch({
      "GET /api/runs/1": makeRun(),
      "GET /api/runs/1/reviews": [],
      "GET /api/runs/1/evidence": evidenceView(),
      "POST /api/runs/1/candidate": { run: makeRun(), reverification: "no_pipeline_registered" },
    });
    const u = userEvent.setup();
    render(<WorkspaceHost runId={1} edit />);
    const editors = await screen.findAllByTestId("monaco");
    await u.type(editors[1], "# edit");
    await u.type(screen.getByLabelText("editor name"), "rachana");
    await u.click(screen.getByText("Save candidate edit"));
    expect(await screen.findByText(/reverification has NOT started/)).toBeInTheDocument();
    const post = calls.find((c) => c.method === "POST")!;
    expect(post.path).toBe("/api/runs/1/candidate");
    expect((post.body as { python_source: string }).python_source).toContain("# edit");
  });

  it("starts read-only and only enables the candidate editor when asked", async () => {
    mockFetch({ "GET /api/runs/1": makeRun(), "GET /api/runs/1/reviews": [], "GET /api/runs/1/evidence": evidenceView() });
    const u = userEvent.setup();
    render(<WorkspaceHost runId={1} />);
    await waitFor(() => expect(screen.getAllByTestId("monaco")).toHaveLength(2));
    expect(screen.getAllByTestId("monaco")[1]).toHaveAttribute("readonly");
    await u.click(screen.getByText("Edit candidate"));
    expect(screen.getAllByTestId("monaco")[1]).not.toHaveAttribute("readonly");
    expect(screen.getAllByTestId("monaco")[0]).toHaveAttribute("readonly"); // the COBOL stays read-only
  });

  it("shows pipeline progress and the running stage, with the candidate locked", async () => {
    mockFetch({
      "GET /api/runs/1": makeRun({ status: "running", progress: { stage: "mutation_testing", completed: 2, total: 8, message: "M2", updated_at: null } }),
      "GET /api/runs/1/reviews": [],
      "GET /api/runs/1/evidence": evidenceView({ status: "running" }),
    });
    render(<WorkspaceHost runId={1} />);
    expect(await screen.findByText("Testing how strong the test cases are")).toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "25");
    expect(screen.getByText("Edit candidate")).toBeDisabled();
  });
});

describe("RunWorkspace polling (mocked API)", () => {
  const progress = (stage: string) => ({ stage, completed: null, total: null, message: "", updated_at: null });
  const queued = makeRun({ status: "pending", python_source: "old = 1\n", evidence: null, progress: progress("queued") });
  const wait = { timeout: POLL_MS * 3 };

  /** Serves whatever `state` currently holds, so a test can move the run forward. */
  function serve(state: { run: ReturnType<typeof makeRun> }) {
    return mockFetch({
      "GET /api/runs/1": () => ({ json: state.run }),
      "GET /api/runs/1/reviews": [],
      "GET /api/runs/1/evidence": evidenceView(),
      "GET /api/runs/1/progress": () => ({ json: { run_id: 1, status: state.run.status, progress: state.run.progress } }),
    });
  }

  it("follows a queued run through running to completed, then loads the result", async () => {
    const state = { run: queued };
    serve(state);
    render(<WorkspaceHost runId={1} />);
    expect(await screen.findByText("Waiting to start")).toBeInTheDocument();
    state.run = { ...queued, status: "running", progress: progress("translating") };
    expect(await screen.findByText("Translating COBOL to Python", undefined, wait)).toBeInTheDocument();
    expect(screen.getByText("Edit candidate")).toBeDisabled();
    state.run = { ...queued, status: "completed", python_source: "new = 2\n", progress: progress("awaiting_review") };
    await waitFor(() => expect(screen.getAllByTestId("monaco")[1]).toHaveValue("new = 2\n"), wait);
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
  }, 15_000);

  it("keeps unsaved edits when the run finishes", async () => {
    const state = { run: queued };
    serve(state);
    const u = userEvent.setup();
    render(<WorkspaceHost runId={1} edit />);
    await u.type((await screen.findAllByTestId("monaco"))[1], "# mine");
    state.run = { ...queued, status: "completed", progress: progress("awaiting_review") };
    expect(await screen.findByText("completed", undefined, wait)).toBeInTheDocument();
    expect((screen.getAllByTestId("monaco")[1] as HTMLTextAreaElement).value).toContain("# mine");
  }, 15_000);

  it("does not poll a pending run that is not queued", async () => {
    const calls = serve({ run: { ...queued, progress: null } });
    render(<WorkspaceHost runId={1} />);
    await screen.findByText("Not started");
    await new Promise((r) => setTimeout(r, POLL_MS + 300));
    expect(calls.filter((c) => c.path.endsWith("/progress"))).toHaveLength(0);
  }, 15_000);
});

describe("CodeEditor", () => {
  it("normalizes CRLF from the editor to LF", async () => {
    const { toLF } = await import("../components/CodeEditor");
    expect(toLF("a\r\nb\rc\n")).toBe("a\nb\nc\n");
  });
});

describe("Home (mocked API)", () => {
  it("creates a run from pasted COBOL and navigates to it", async () => {
    const calls = mockFetch({ "GET /api/runs": [], "POST /api/runs": makeRun({ id: 7 }) });
    let nav = "";
    const u = userEvent.setup();
    render(<Home navigate={(h) => { nav = h; }} />);
    await screen.findByText(/No runs yet/);
    await u.type(screen.getByLabelText("run name"), "interest");
    await u.type(screen.getByLabelText("cobol source"), "PROGRAM");
    await u.click(screen.getByText("Create Run"));
    await waitFor(() => expect(nav).toBe("#/runs/7"));
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ name: "interest", cobol_source: "PROGRAM" });
  });
});
