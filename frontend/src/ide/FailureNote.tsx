import type { Run } from "../api/types";
import { parseFailure } from "../lib/evidence";

export function FailureNote({ run }: { run: Run }) {
  const f = parseFailure(run);
  return f && (
    <div role="status">
      <p className="tone-bad"><b>{f.headline}.</b> {f.explanation}</p>
      {f.technical && <p className="mono">{f.technical}</p>}
    </div>
  );
}
