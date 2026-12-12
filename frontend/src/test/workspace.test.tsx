import { describe, expect, it } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { RunWorkspace } from "../pages/RunWorkspace";
import { RunsList } from "../pages/RunsList";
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
    render(<RunWorkspace runId={1} />);
    const editors = await screen.findAllByTestId("monaco");
    await u.type(editors[1], "# edit");
    await u.type(screen.getByLabelText("editor name"), "rachana");
    await u.click(screen.getByText("Save candidate edit"));
    expect(await screen.findByRole("status")).toHaveTextContent("reverification has NOT started");
    const post = calls.find((c) => c.method === "POST")!;
    expect(post.path).toBe("/api/runs/1/candidate");
    expect((post.body as { python_source: string }).python_source).toContain("# edit");
  });

  it("shows pipeline progress and disables review while running", async () => {
    mockFetch({
      "GET /api/runs/1": makeRun({ status: "running", progress: { stage: "mutation_testing", completed: 2, total: 8, message: "M2", updated_at: null } }),
      "GET /api/runs/1/reviews": [],
      "GET /api/runs/1/evidence": evidenceView({ status: "running" }),
    });
    const u = userEvent.setup();
    render(<RunWorkspace runId={1} />);
    expect(await screen.findByText("mutation_testing")).toBeInTheDocument();
    expect(screen.getByText("2/8")).toBeInTheDocument();
    await u.click(screen.getByRole("tab", { name: "evidence & review" }));
    expect(screen.getByText("Accept")).toBeDisabled();
  });
});

describe("CodeEditor", () => {
  it("normalizes CRLF from the editor to LF", async () => {
    const { toLF } = await import("../components/CodeEditor");
    expect(toLF("a\r\nb\rc\n")).toBe("a\nb\nc\n");
  });
});

describe("RunsList (mocked API)", () => {
  it("creates a run from pasted COBOL and navigates to it", async () => {
    const calls = mockFetch({ "GET /api/runs": [], "POST /api/runs": makeRun({ id: 7 }) });
    let nav = "";
    const u = userEvent.setup();
    render(<RunsList navigate={(h) => { nav = h; }} />);
    await screen.findByText("No runs yet.");
    await u.type(screen.getByLabelText("run name"), "interest");
    await u.type(screen.getByLabelText("cobol source"), "PROGRAM");
    await u.click(screen.getByText("Create run"));
    await waitFor(() => expect(nav).toBe("#/runs/7"));
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ name: "interest", cobol_source: "PROGRAM" });
  });
});
