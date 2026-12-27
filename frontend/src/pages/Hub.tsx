import { useEffect, useState } from "react";
import { Plus } from "lucide-react";
import { Mark, Wordmark } from "../ui/Brand";
import { ThemeToggle } from "../ui/ThemeToggle";
import { ImportForm } from "../ui/ImportForm";
import { RunForm } from "../ui/RunForm";
import { api } from "../api/client";
import type { Project, Run } from "../api/types";
import { errorText, stageLabel } from "../lib/runState";
import { lastOpened } from "../lib/opened";
import { go } from "../nav";
import "../styles/app.css";
import "../styles/live.css";

interface Row extends Project { state: string; programs: number | string }

const title = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

/** Status is the newest run's, programs are counted in the newest snapshot. A dash means it could not be read. */
async function row(p: Project): Promise<Row> {
  try {
    const detail = await api.project(p.id);
    const snapshot = detail.snapshots.reduce((n, x) => Math.max(n, x.id), 0);
    const latest = [...detail.runs].sort((a, b) => b.id - a.id)[0];
    if (!snapshot) return { ...p, state: "No source", programs: 0 };
    const files = await api.projectFiles(p.id, snapshot);
    return { ...p, state: latest ? title(latest.status) : "Imported", programs: files.files.filter((f) => f.program_ids.length).length };
  } catch { return { ...p, state: "—", programs: "—" }; }
}

export function Hub({ creating }: { creating: boolean }) {
  const [projects, setProjects] = useState<Row[] | null>(null);
  const [runs, setRuns] = useState<Run[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tries, setTries] = useState(0);
  const [single, setSingle] = useState(false);

  useEffect(() => {
    let live = true;
    setError(null);
    api.projects().then((list) => Promise.all(list.map(row))).then((rows) => { if (live) setProjects(rows); }).catch((e) => { if (live) setError(errorText(e)); });
    api.listRuns().then((r) => { if (live) setRuns(r); }).catch(() => {});
    return () => { live = false; };
  }, [creating, tries]);

  return (
    <div className="page dark">
      <header className="topbar">
        <a className="brand" href="#/" aria-label="VeriShift home"><Mark /><Wordmark height={13} /></a>
        <div className="top-actions" style={{ marginLeft: "auto" }}><ThemeToggle /></div>
      </header>
      <div className="hub">
        <section>
          <div className="section-head">
            <h1>Projects</h1>
            {!creating && <button className="btn" onClick={() => go("/projects/new")}><Plus size={14} />New project</button>}
          </div>
          {error && <p className="note tone-bad" role="alert">Could not load projects: {error}. <button className="link" onClick={() => setTries(tries + 1)}>Retry</button></p>}
          <table className="projects">
            <thead><tr><th>Name</th><th>Status</th><th>Programs</th><th>Last opened</th></tr></thead>
            <tbody>{projects?.map((p) => (
              <tr key={p.id}>
                <td><button className="project-link" onClick={() => go(`/overview?project=${p.id}`)}>{p.name}</button></td>
                <td>{p.state}</td><td>{p.programs}</td><td>{lastOpened(p.id)}</td>
              </tr>
            ))}</tbody>
          </table>
          {!projects ? !error && <p className="note">Loading…</p> : !projects.length && <p className="note">No projects yet. Create one to import COBOL source.</p>}

          <details className="earlier">
            <summary>Runs and single programs{runs ? ` (${runs.length})` : ""}</summary>
            <button className="btn small ghost" aria-expanded={single} onClick={() => setSingle(!single)}>Single COBOL program</button>
            {single && <RunForm />}
            {!!runs?.length && <table className="projects">
              <thead><tr><th>Name</th><th>Status</th><th>Stage</th><th>Created</th></tr></thead>
              <tbody>{runs.map((r) => (
                <tr key={r.id}>
                  <td><button className="project-link" onClick={() => go(`/workspace?run=${r.id}`)}>{r.name}</button></td>
                  <td>{r.status}</td><td>{r.progress ? stageLabel(r.progress.stage) : ""}</td><td>{new Date(r.created_at).toLocaleString()}</td>
                </tr>
              ))}</tbody>
            </table>}
          </details>
        </section>
        {creating && <ImportForm onDone={(id) => go(`/workspace?project=${id}`)} onCancel={() => go("/projects")} />}
      </div>
    </div>
  );
}
