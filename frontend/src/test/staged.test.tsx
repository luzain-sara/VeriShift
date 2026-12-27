import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { clearAnalysis } from "../lib/analysis";
import { mockFetch } from "./fetchMock";

vi.mock("../ide/CodeEditor", () => ({ CodeEditor: ({ value }: { value: string }) => <pre>{value}</pre>, editorOptions: () => ({}) }));

const file = (path: string, entry_point: boolean) => ({ path, kind: "program", program_ids: ["A"], entry_point, sha256: "x", size_bytes: 1 });
const content = (path: string) => [`GET /api/projects/3/files/content?path=${encodeURIComponent(path)}&snapshot_id=9`, { path, content: "identification division.\n" }];

beforeEach(() => {
  localStorage.clear();
  clearAnalysis();
  vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} }); // jsdom has none
});

describe("staged flow", () => {
  it("extracts on opening Code, and converts only on the button, without tests or verification", async () => {
    const calls = mockFetch({
      "GET /api/projects/3": { id: 3, name: "Bank", snapshots: [{ id: 9 }], runs: [] },
      "GET /api/projects/3/files?snapshot_id=9": { files: [file("MAIN.CBL", true)] },
      ...Object.fromEntries([content("MAIN.CBL")]),
      "GET /api/projects/3/dependencies?snapshot_id=9&module_path=MAIN.CBL": { edges: [], issues: [], module: { path: "MAIN.CBL", supported: true, issues: [], used_files: ["MAIN.CBL"], explanation: "" } },
      "GET /api/projects/3/rules?snapshot_id=9&module_path=MAIN.CBL": { complete: true, limitations: [], rules: [{ id: "X-1", kind: "branch", condition_text: "DAYS <= 5", actions: ["move 0 to fee"], lines: [1], source_refs: [{ path: "MAIN.CBL", start_line: 1, end_line: 1 }] }] },
      "POST /api/runs": { id: 7 },
      "POST /api/runs/7/translate": { run_id: 7, translation: "queued" },
    });
    window.location.hash = "#/workspace?project=3";
    render(<App />);
    const convert = await screen.findByRole("button", { name: "Convert Repository to Python" }, { timeout: 4000 });
    expect(screen.getByText("DAYS <= 5: move 0 to fee")).toBeInTheDocument();
    expect(calls.filter((c) => c.method !== "GET")).toEqual([]);
    fireEvent.click(convert);
    await waitFor(() => expect(window.location.hash).toBe("#/workspace?run=7"));
    const sent = calls.filter((c) => c.method === "POST");
    expect(sent.map((c) => c.path)).toEqual(["/api/runs", "/api/runs/7/translate"]);
    expect(sent[0].body).not.toHaveProperty("test_cases");
    expect(sent[1].body).toEqual({ verify: false });
  });
});
