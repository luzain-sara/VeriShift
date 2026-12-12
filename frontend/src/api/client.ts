import type {
  EvidenceView, ExecuteRequest, ExecuteResponse, Health, Progress, Review, ReviewDecision, Run, RunStatus, TestCase,
} from "./types";

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: { "content-type": "application/json", ...(init?.headers ?? {}) },
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const j = await res.json();
      detail = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
    } catch { /* non-JSON error body */ }
    throw new ApiError(res.status, detail);
  }
  return res.json() as Promise<T>;
}

const json = (body: unknown) => JSON.stringify(body);

export const api = {
  health: () => req<Health>("/api/health"),
  execute: (body: ExecuteRequest) => req<ExecuteResponse>("/api/execute", { method: "POST", body: json(body) }),
  listRuns: () => req<Run[]>("/api/runs"),
  getRun: (id: number) => req<Run>(`/api/runs/${id}`),
  createRun: (body: { name: string; cobol_source: string; python_source?: string | null; test_cases?: TestCase[] }) =>
    req<Run>("/api/runs", { method: "POST", body: json(body) }),
  updateRun: (id: number, body: Partial<{ status: RunStatus; python_source: string; test_cases: TestCase[] }>) =>
    req<Run>(`/api/runs/${id}`, { method: "PATCH", body: json(body) }),
  progress: (id: number) =>
    req<{ run_id: number; status: RunStatus; progress: Progress | null }>(`/api/runs/${id}/progress`),
  evidence: (id: number) => req<EvidenceView>(`/api/runs/${id}/evidence`),
  editCandidate: (id: number, body: { python_source: string; editor: string; comment?: string }) =>
    req<{ run: Run; reverification: "queued" | "no_pipeline_registered" }>(
      `/api/runs/${id}/candidate`, { method: "POST", body: json(body) }),
  listReviews: (id: number) => req<Review[]>(`/api/runs/${id}/reviews`),
  addReview: (id: number, body: { reviewer: string; decision: ReviewDecision; comment?: string; target?: string | null }) =>
    req<Review>(`/api/runs/${id}/reviews`, { method: "POST", body: json(body) }),
  exportUrl: (id: number) => `/api/runs/${id}/export`,
};
