import { describe, expect, it } from "vitest";
import { api, ApiError } from "../api/client";
import { mockFetch } from "./fetchMock";

describe("api client (mocked fetch)", () => {
  it("never reads a missing AI usage status as recorded", async () => {
    mockFetch({ "GET /api/runs/3/ai-usage": { run_id: 3, calls: [] } });
    expect((await api.aiUsage(3)).status).toBe("unavailable");
  });

  it("keeps the code of a structured error and lists its issues", async () => {
    mockFetch({ "POST /api/runs/3/reverify": () => ({ status: 409, json: { detail: { code: "stale_candidate", message: "reload the run" } } }) });
    await expect(api.reverify(3, "a")).rejects.toMatchObject({ status: 409, code: "stale_candidate", message: "reload the run" });
  });

  it("posts candidate edits and reviews to the right endpoints", async () => {
    const calls = mockFetch({
      "POST /api/runs/3/candidate": { run: {}, reverification: "no_pipeline_registered" },
      "POST /api/runs/3/reviews": { id: 1 },
    });
    await api.editCandidate(3, { python_source: "x", editor: "r" });
    await api.addReview(3, { reviewer: "r", decision: "approve" });
    expect(calls.map((c) => c.path)).toEqual(["/api/runs/3/candidate", "/api/runs/3/reviews"]);
    expect(calls[1].body).toEqual({ reviewer: "r", decision: "approve" });
  });

  it("surfaces FastAPI error detail", async () => {
    mockFetch({ "PATCH /api/runs/1": () => ({ status: 409, json: { detail: "invalid status transition running -> pending" } }) });
    await expect(api.updateRun(1, { status: "pending" })).rejects.toEqual(
      new ApiError(409, "invalid status transition running -> pending"));
  });
});
