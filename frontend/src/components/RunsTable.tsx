import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { Run } from "../api/types";
import { errorText } from "../lib/runState";
import { StatusBadge } from "./Badges";
import { OutcomeText } from "./OutcomeBanner";

/** Run history: every stored run with its status and result, each linking to its workspace. */
export function RunsTable({ onOpen }: { onOpen?: () => void }) {
  const [runs, setRuns] = useState<Run[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { api.listRuns().then(setRuns).catch((e) => setError(errorText(e))); }, []);

  if (runs === null)
    return error ? <p role="alert" className="loading error">Runs could not be loaded: {error}.</p>
      : <p className="loading">Loading runs…</p>;
  if (runs.length === 0)
    return <div className="empty"><b>No runs yet</b>Create a run above to start your first modernization.</div>;
  return (
    <div className="tablewrap">
      <table className="tbl" aria-label="runs">
        <thead><tr><th>#</th><th>Name</th><th>Status</th><th>Result</th><th>Created</th></tr></thead>
        <tbody>
          {runs.map((r) => (
            <tr key={r.id}>
              <td className="num">{r.id}</td>
              <td><a href={`#/runs/${r.id}`} onClick={onOpen}>{r.name}</a></td>
              <td><StatusBadge status={r.status} /></td>
              <td><OutcomeText run={r} /></td>
              <td>{new Date(r.created_at).toLocaleString()}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
