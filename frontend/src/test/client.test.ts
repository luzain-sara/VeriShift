import { describe, expect, it } from "vitest";
import { api, ApiError } from "../api/client";
import { mockFetch } from "./fetchMock";

describe("api client (mocked fetch)", () => {
  it("sends execute requests in the backend contract shape", async () => {
    const calls = mockFetch({ "POST /api/execute": { language: "cobol", results: [], mode: "batch", compile: null } });
    await api.execute({ language: "cobol", source: "X", test_cases: [{ id: "a" }], mode: "batch" });
    expect(calls[0]).toEqual({ method: "POST", path: "/api/execute",
      body: { language: "cobol", source: "X", test_cases: [{ id: "a" }], mode: "batch" } });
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
