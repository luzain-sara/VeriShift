import type {
  AiUsage, Dependencies, ModuleRules, EvidenceView, Health, MainframeStatus, Progress, Project, ProjectDetail, ProjectFiles,
  ExtractedRule, RepairProposal, Review, RunRule, ReviewDecision, Run, RunStatus, TestCase, TestProposal, VersionList,
} from "./types";

export class ApiError extends Error {
  constructor(public status: number, message: string, public code: string | null = null) { super(message); }
}

/** Errors are a string, `{code, message, issues?}`, or a list of field errors. */
function failure(status: number, statusText: string, detail: unknown): ApiError {
  if (typeof detail === "string") return new ApiError(status, detail);
  if (Array.isArray(detail))
    return new ApiError(status, detail.map((d) => `${(d.loc ?? []).slice(1).join(".")}: ${d.msg}`).join("; "));
  if (detail && typeof detail === "object") {
    const d = detail as { code?: string; message?: string; issues?: { path?: string; line?: number; message?: string }[] };
    const issues = (d.issues ?? []).map((i) => [i.path, i.line, i.message].filter(Boolean).join(" ")).join("; ");
    return new ApiError(status, [d.message ?? d.code, issues].filter(Boolean).join(": "), d.code ?? null);
  }
  return new ApiError(status, statusText);
}

async function send(path: string, init?: RequestInit): Promise<Response> {
  const res = await fetch(path, { ...init, headers: { "content-type": "application/json", ...(init?.headers ?? {}) } });
  if (!res.ok) {
    let detail: unknown;
    try { detail = (await res.json()).detail; } catch { /* non-JSON error body */ }
    const error = failure(res.status, res.statusText, detail);
    const wait = res.status === 429 ? res.headers?.get("retry-after") : null;
    if (wait) error.message += ` (retry after ${wait} s)`;
    throw error;
  }
  return res;
}

const req = <T>(path: string, init?: RequestInit) => send(path, init).then((r) => r.json() as Promise<T>);
const post = <T>(path: string, body: unknown) => req<T>(path, { method: "POST", body: JSON.stringify(body) });
const at = (query: Record<string, string | number>) => `?${new URLSearchParams(Object.entries(query).map(([k, v]) => [k, String(v)]))}`;

export interface NewRun {
  name: string; test_cases?: TestCase[]; python_source?: string | null; cobol_source?: string;
  project_id?: number; snapshot_id?: number; module_path?: string;
  submitted_from?: "studio" | "github" | "vscode";
}
export interface ReviewInput {
  reviewer: string; decision: ReviewDecision; comment?: string;
  expected_candidate_sha256?: string | null; expected_evidence_revision?: string | null;
}

export const api = {
  health: () => req<Health>("/api/health"),
  listRuns: () => req<Run[]>("/api/runs"),
  getRun: (id: number) => req<Run>(`/api/runs/${id}`),
  createRun: (body: NewRun) => post<Run>("/api/runs", body),
  updateRun: (id: number, body: Partial<{ status: RunStatus; test_cases: TestCase[] }>) =>
    req<Run>(`/api/runs/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  progress: (id: number) => req<{ run_id: number; status: RunStatus; progress: Progress | null }>(`/api/runs/${id}/progress`),
  evidence: (id: number) => req<EvidenceView>(`/api/runs/${id}/evidence`),
  editCandidate: (id: number, body: { python_source: string; editor: string; expected_candidate_sha256?: string | null }) =>
    post<{ run: Run; reverification: string }>(`/api/runs/${id}/candidate`, body),
  translate: (id: number, verify = false) => post<{ translation: string }>(`/api/runs/${id}/translate`, { verify }),
  reverify: (id: number, sha: string, tests?: TestCase[]) => post<{ reverification: string }>(`/api/runs/${id}/reverify`, { expected_candidate_sha256: sha, ...(tests ? { test_cases: tests } : {}) }),
  cancel: (id: number, editor: string) => post<{ state: string }>(`/api/runs/${id}/cancel`, { editor }),
  listReviews: (id: number) => req<Review[]>(`/api/runs/${id}/reviews`),
  addReview: (id: number, body: ReviewInput) => post<Review>(`/api/runs/${id}/reviews`, body),
  /** The export is also the only place the server states which decision is current. */
  exportRun: (id: number) => req<{ latest_human_decision: ReviewDecision | null }>(`/api/runs/${id}/export`),
  exportUrl: (id: number) => `/api/runs/${id}/export`,
  versions: (id: number) => req<VersionList>(`/api/runs/${id}/versions`),
  restoreVersion: (id: number, version: number, body: { editor: string; expected_candidate_sha256: string }) =>
    post<unknown>(`/api/runs/${id}/versions/${version}/restore`, body),
  async aiUsage(id: number): Promise<AiUsage> {
    const res = await send(`/api/runs/${id}/ai-usage`);
    const body = (await res.json()) as { calls: AiUsage["calls"] };
    const status = res.headers?.get("x-ai-usage-status");
    return { calls: body.calls ?? [], status: status === "recorded" || status === "pending" ? status : "unavailable" };
  },
  repairs: (id: number) => req<RepairProposal[]>(`/api/runs/${id}/repair-proposals`),
  proposeRepair: (id: number, sha: string) => post<RepairProposal>(`/api/runs/${id}/repair-proposals`, { expected_candidate_sha256: sha, background: true }),
  applyRepair: (id: number, proposal: number, body: { editor: string; expected_candidate_sha256: string }) =>
    post<unknown>(`/api/runs/${id}/repair-proposals/${proposal}/apply`, body),
  rejectRepair: (id: number, proposal: number, editor: string) => post<unknown>(`/api/runs/${id}/repair-proposals/${proposal}/reject`, { editor }),
  runRules: (id: number) => req<{ rules: RunRule[] }>(`/api/runs/${id}/rules`),
  extractedRules: (id: number) => req<{ rules: ExtractedRule[]; limitations: string[] }>(`/api/runs/${id}/extracted-rules`),
  testProposals: (id: number) => req<{ evidence_current: boolean; proposals: TestProposal[] }>(`/api/runs/${id}/test-proposals`),

  projects: () => req<Project[]>("/api/projects"),
  project: (id: number) => req<ProjectDetail>(`/api/projects/${id}`),
  createProject: (name: string) => post<Project>("/api/projects", { name }),
  importFiles: (id: number, files: { path: string; content: string }[]) => post<{ snapshot: { id: number } }>(`/api/projects/${id}/import`, { files }),
  importGit: (id: number, body: { repository_url: string; ref?: string; subdirectory?: string }) =>
    post<{ snapshot: { id: number }; skipped_count: number; notes: string[] }>(`/api/projects/${id}/import-git`, body),
  mainframeStatus: () => req<MainframeStatus>("/api/mainframe/status"),
  importMainframe: (id: number, dataset: string) =>
    post<{ snapshot: { id: number } }>(`/api/projects/${id}/import-zosmf`, { sources: [{ dataset }] }),
  projectFiles: (id: number, snapshot: number) => req<ProjectFiles>(`/api/projects/${id}/files${at({ snapshot_id: snapshot })}`),
  fileContent: (id: number, path: string, snapshot: number) =>
    req<{ path: string; content: string }>(`/api/projects/${id}/files/content${at({ path, snapshot_id: snapshot })}`),
  moduleRules: (id: number, snapshot: number, module: string) =>
    req<ModuleRules>(`/api/projects/${id}/rules${at({ snapshot_id: snapshot, module_path: module })}`),
  dependencies: (id: number, snapshot: number, module?: string) =>
    req<Dependencies>(`/api/projects/${id}/dependencies${at(module ? { snapshot_id: snapshot, module_path: module } : { snapshot_id: snapshot })}`),
  checkpoints: (id: number) => req<{ id: number; name: string; created_at: string }[]>(`/api/projects/${id}/checkpoints`),
  createCheckpoint: (id: number, name: string, by: string) => post<unknown>(`/api/projects/${id}/checkpoints`, { name, created_by: by }),
  checkpoint: (id: number, checkpoint: number) =>
    req<{ entries: { run_id: number; current_candidate_sha256: string | null; differs: boolean }[] }>(`/api/projects/${id}/checkpoints/${checkpoint}`),
  restoreCheckpoint: (id: number, checkpoint: number, body: { editor: string; expected_candidate_sha256s: Record<string, string> }) =>
    post<{ restored: number[]; skipped: { run_id: number; reason: string }[] }>(`/api/projects/${id}/checkpoints/${checkpoint}/restore`, body),
};
