import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { App } from "../App";
import { RunForm } from "../ui/RunForm";
import { RepairOutcome } from "../ide/SidePanel";
import { candidateOrigin } from "../lib/provenance";
import type { RepairProposal, VersionList } from "../api/types";
import { mockFetch } from "./fetchMock";

const health = (translation: boolean) => ({ status: "ok", docker: { available: true, detail: "t" }, translation: { available: translation, model: "m" } });
const picked = (path: string) => Object.assign(new File(["x"], path.split("/").pop()!), { webkitRelativePath: path });

beforeEach(() => localStorage.clear());

describe("upload", () => {
  it("adds to the chosen files, accepts every backend suffix and removes one before import", async () => {
    const calls = mockFetch({ "GET /api/projects": [], "GET /api/runs": [], "POST /api/projects": { id: 3 }, "POST /api/projects/3/import": { snapshot: { id: 9 } } });
    window.location.hash = "#/projects/new";
    render(<App />);
    const folder = await screen.findByLabelText("Folder");
    fireEvent.change(folder, { target: { files: ["r/MAIN.cobol", "r/A.copy"].map(picked) } });
    fireEvent.change(folder, { target: { files: ["r/B.cpy"].map(picked) } });
    fireEvent.click(await screen.findByRole("button", { name: "Remove A.copy" }));
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));
    await waitFor(() => expect(calls.some((c) => c.path === "/api/projects/3/import")).toBe(true));
    expect((calls.find((c) => c.path === "/api/projects/3/import")!.body as { files: { path: string }[] }).files.map((f) => f.path)).toEqual(["MAIN.cobol", "B.cpy"]);
  });
});

describe("run modes", () => {
  const fill = () => {
    fireEvent.change(screen.getByLabelText("COBOL source"), { target: { value: "* c" } });
    fireEvent.change(screen.getByLabelText(/Test cases \(required\)/), { target: { value: "1\n" } });
  };

  it("sends the supplied Python only in the existing-Python mode", async () => {
    const calls = mockFetch({ "GET /api/health": health(true), "POST /api/runs": { id: 5 } });
    render(<RunForm />);
    fill();
    fireEvent.click(screen.getByRole("button", { name: "Verify existing Python" }));
    fireEvent.click(screen.getByRole("button", { name: "Create verification run" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Add the Python you want verified.");
    fireEvent.change(screen.getByLabelText("Python candidate (required)"), { target: { value: "print(1)" } });
    fireEvent.click(screen.getByRole("button", { name: "Create verification run" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.method === "POST")!.body).toMatchObject({ python_source: "print(1)", submitted_from: "studio" });
  });

  it("blocks modernizing without a translator, but not verifying existing Python", async () => {
    mockFetch({ "GET /api/health": health(false) });
    render(<RunForm />);
    fill();
    expect(await screen.findByRole("alert")).toHaveTextContent("it cannot modernize");
    expect(screen.getByRole("button", { name: "Start modernization" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Verify existing Python" }));
    expect(screen.getByRole("button", { name: "Create verification run" })).toBeEnabled();
  });
});

describe("repair outcome", () => {
  const show = (after: RepairProposal["verification_after"]) => render(<RepairOutcome repair={{ verification_after: after, mismatched_before: 2 } as RepairProposal} />).container;

  it("passes only a complete real execution where every case matches", () => {
    expect(within(show({ status: "executed", execution_mode: "docker", total: 3, matched: 3 })).getByRole("status")).toHaveTextContent("Before: 2 failing. After: 3 of 3 cases match. Still needs your approval");
    for (const after of [
      { status: "executed", execution_mode: "mock", total: 3, matched: 3 },
      { status: "executed", execution_mode: "docker", total: 3, matched: 2 },
      { status: "incomplete", execution_mode: "docker", total: 3, matched: 3 },
      { status: "not_executed", execution_mode: "docker", total: 0, matched: 0 },
    ]) expect(show(after)).toHaveTextContent("The repair is not verified.");
    expect(show({ status: "pending" })).toHaveTextContent("not re-verified yet");
  });
});

describe("candidate origin", () => {
  it("names who wrote the current version, and nothing when it is not recorded", () => {
    const list = (origin: string) => ({ current_version: 2, versions: [{ version: 1, origin: "pipeline" }, { version: 2, origin }] }) as VersionList;
    expect(candidateOrigin(list("supplied"))).toBe("Externally supplied Python");
    expect(candidateOrigin(list("patch"))).toBe("Changed through the API (patch)");
    expect(candidateOrigin(null)).toBeNull();
  });
});
