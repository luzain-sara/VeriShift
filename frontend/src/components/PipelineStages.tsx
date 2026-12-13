import { CheckCircle2, Circle, Loader2, ShieldQuestion, XCircle } from "lucide-react";
import type { Review, Run } from "../api/types";
import { pipelineStages, type StageState } from "../lib/evidence";

const LABEL: Record<StageState, string> = { pending: "Pending", running: "Running", completed: "Completed", failed: "Failed", awaiting: "Awaiting review" };

function Icon({ state }: { state: StageState }) {
  const p = { size: 20, "aria-hidden": true } as const;
  return state === "completed" ? <CheckCircle2 {...p} /> : state === "running" ? <Loader2 {...p} className="spin" />
    : state === "failed" ? <XCircle {...p} /> : state === "awaiting" ? <ShieldQuestion {...p} /> : <Circle {...p} />;
}

/** The four stages, derived from the run's lifecycle and stored evidence only. */
export function PipelineStages({ run, reviews }: { run: Run; reviews: Review[] }) {
  const stages = pipelineStages(run, reviews);
  return (
    <ol className="stages" aria-label="pipeline stages" style={{ listStyle: "none", padding: 0, marginTop: 0 }}>
      {stages.map((s, i) => (
        <li key={s.key} className={`stage ${s.state}`} data-state={s.state}>
          <span><span className="sn">{i + 1}. {LABEL[s.state]}{s.note && s.state !== "awaiting" ? ` · ${s.note}` : ""}</span>{s.label}</span>
          <span className="si"><Icon state={s.state} /></span>
        </li>
      ))}
    </ol>
  );
}
