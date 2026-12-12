import type { ExecutionMode, RunStatus } from "../api/types";

export function ModeBadge({ mode }: { mode: ExecutionMode | undefined }) {
  if (mode === "docker") return <span className="badge docker" title="Produced by real Docker sandbox execution">DOCKER</span>;
  if (mode === "mock") return <span className="badge mock" title="NOT produced by real sandbox execution">MOCK — not real execution</span>;
  return <span className="badge unknown">mode unknown</span>;
}

export function StatusBadge({ status }: { status: RunStatus }) {
  return <span className={`badge status-${status}`}>{status}</span>;
}

export function SampleBanner() {
  return (
    <div role="alert" className="sample-banner">
      SAMPLE DATA — fabricated for UI demonstration. These numbers are not results of any real execution,
      verification or mutation run.
    </div>
  );
}
