import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { Run } from "../api/types";
import { StatusBadge } from "../components/Badges";

export function RunsList({ navigate }: { navigate: (hash: string) => void }) {
  const [runs, setRuns] = useState<Run[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [cobol, setCobol] = useState("");

  useEffect(() => { api.listRuns().then(setRuns).catch((e) => setError(String(e))); }, []);

  async function onFile(f: File | undefined) {
    if (!f) return;
    setCobol(await f.text());
    if (!name) setName(f.name.replace(/\.(cbl|cob|cobol)$/i, ""));
  }

  async function create() {
    setError(null);
    try {
      const r = await api.createRun({ name, cobol_source: cobol });
      navigate(`#/runs/${r.id}`);
    } catch (e) { setError(String(e)); }
  }

  return (
    <div>
      <section>
        <h2>New modernization run</h2>
        <div className="row">
          <input aria-label="run name" placeholder="run name" value={name} onChange={(e) => setName(e.target.value)} />
          <input aria-label="upload cobol" type="file" accept=".cbl,.cob,.cobol,.txt" onChange={(e) => onFile(e.target.files?.[0])} />
        </div>
        <textarea aria-label="cobol source" rows={8} placeholder="…or paste COBOL source" value={cobol}
                  onChange={(e) => setCobol(e.target.value)} />
        <button onClick={create} disabled={!name.trim() || !cobol.trim()}>Create run</button>
      </section>
      {error && <p role="alert" className="error">{error}</p>}
      <section>
        <h2>Runs</h2>
        {runs === null ? <p className="muted">Loading…</p> : runs.length === 0 ? <p className="muted">No runs yet.</p> : (
          <table className="tbl">
            <thead><tr><th>#</th><th>Name</th><th>Status</th><th>Created</th></tr></thead>
            <tbody>
              {runs.map((r) => (
                <tr key={r.id}>
                  <td>{r.id}</td><td><a href={`#/runs/${r.id}`}>{r.name}</a></td>
                  <td><StatusBadge status={r.status} /></td><td>{new Date(r.created_at).toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <p><a href="#/sample">View sample dashboards (clearly labelled sample data)</a></p>
      </section>
    </div>
  );
}
