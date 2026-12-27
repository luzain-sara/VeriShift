import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { App } from "../App";
import { mockFetch } from "./fetchMock";
import { describe, expect, it } from "vitest";
import type { Run } from "../api/types";
import { situation } from "../lib/runState";

const run = {
  id: 1, name: "Bank", cobol_source: "x", python_source: null, status: "pending", progress: null,
  test_cases: [{ id: "T1", stdin: "1\n", origin: "manual", description: null }], source_files: [],
  created_at: "2026-12-27T10:00:00Z",
} as unknown as Run;
const queued = { stage: "queued", message: "", completed: null, total: null, updated_at: "" };

describe("translation state", () => {
  it("tells apart not started, waiting, unconfigured, failed and verification", () => {
    const of = (extra: object) => situation({ ...run, ...extra } as Run).title;
    expect(of({})).toBe("Translation not started");
    expect(of({ progress: queued })).toBe("Waiting for translation");
    expect(of({ python_source: "print()" })).toBe("Verification not started");
    expect(of({ status: "failed", progress: { ...queued, message: "The verification pipeline is not configured, so this run could not start." } })).toBe("Gemini is not configured");
    expect(of({ status: "failed", progress: { ...queued, stage: "translating", message: "Pipeline stopped (IntelligenceError: api_failure)" } })).toMatch(/^Translation failed/);
  });

  it("retries the same run with one request, and leaves its tests alone", async () => {
    const calls = mockFetch({
      "GET /api/health": { status: "ok", docker: { available: true, detail: "t" }, translation: { available: true, model: "m" } },
      "GET /api/runs/1": { ...run, status: "failed", progress: { ...queued, stage: "translating", message: "Pipeline stopped (IntelligenceError: transient). Gemini answered HTTP 503 UNAVAILABLE." } },
      "GET /api/runs/1/reviews": [], "GET /api/runs/1/export": { latest_human_decision: null }, "GET /api/runs/1/ai-usage": { calls: [] },
      "GET /api/runs/1/evidence": { candidate_sha256: null, stale: false, stale_reasons: [], evidence: null, verification: null, mutation: null },
      "POST /api/runs/1/translate": { run_id: 1, translation: "queued" },
    });
    window.location.hash = "#/overview?run=1";
    render(<App />);
    expect((await screen.findAllByText(/HTTP 503 UNAVAILABLE/)).length).toBeGreaterThan(0);
    const retry = await screen.findByRole("button", { name: /Retry translation/ });
    await waitFor(() => expect(retry).toBeEnabled());
    fireEvent.click(retry);
    await waitFor(() => expect(calls.some((c) => c.path === "/api/runs/1/translate")).toBe(true));
    expect(calls.some((c) => c.method === "PATCH")).toBe(false);
  });
});

