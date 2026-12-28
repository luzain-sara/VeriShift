import { useCallback, useEffect, useRef, useState, type ChangeEvent, type ReactNode } from "react";
import { ChevronRight, FileCode, Folder, Laptop, Upload } from "lucide-react";
import { api } from "../api/client";
import type { AiUsage, Dependencies, ProjectDetail, ProjectFiles } from "../api/types";
import { ImportForm, readText, sortPicked } from "../ui/ImportForm";
import { RunForm } from "../ui/RunForm";
import { useStore } from "../state/store";
import { markOpened, wanted } from "../lib/opened";
import { clearAnalysis } from "../lib/analysis";
import { FailureNote } from "../ide/FailureNote";
import { StartTranslation } from "../ide/StartTranslation";
import { RuleEvidence } from "../ide/RuleEvidence";
import { errorText, situation } from "../lib/runState";
import { findings, status } from "../lib/view";
import { go } from "../nav";

export function Overview({ projectId }: { projectId: number | null }) {
  const s = useStore();
  if (s.runId !== null) return s.run ? <RunSummary /> : <div className="empty"><p>{s.error ? "Nothing to show." : "Loading run"}</p></div>;
  if (projectId !== null) return <ProjectView id={projectId} />;
  return <div className="empty"><h2>No project open</h2><button className="btn" onClick={() => go("/projects")}>Projects and runs</button></div>;
}

const lineCount = (text: string) => text.trimEnd().split("\n").length;
interface Row { path: string; status?: string; /** a plain fact, not a problem */ note?: string; lines?: number; open: () => void }

/** Imports a picked folder or files as the project's source, then opens Code so it is read afresh. */
async function importPicked(project: number, list: File[]) {
  const { accepted } = sortPicked(list.map((file) => ({ file, path: file.webkitRelativePath ? file.webkitRelativePath.split("/").slice(1).join("/") : file.name })));
  if (!accepted.length) throw new Error("None of the chosen files is a .cbl, .cob or .cpy file.");
  await api.importFiles(project, await Promise.all(accepted.map(async (f) => ({ path: f.path, content: await readText(f.file) }))));
  clearAnalysis();
  go(`/workspace?project=${project}`);
}
const failure = (e: unknown) => (e instanceof TypeError ? errorText(e) : e instanceof Error ? e.message : String(e));

function Dir({ name, depth, children }: { name: string; depth: number; children: ReactNode }) {
  const [isOpen, setOpen] = useState(true);
  return (
    <li>
      <button className="row folder" style={{ paddingLeft: 16 + depth * 24 }} aria-expanded={isOpen} onClick={() => setOpen(!isOpen)}>
        <span><ChevronRight className="chevron" size={14} aria-hidden="true" /><Folder size={16} aria-hidden="true" />{name}</span>
      </button>
      <div className="fold" data-open={isOpen} inert={!isOpen}><ul>{children}</ul></div>
    </li>
  );
}

/** The imported folders, one level of rows per directory level. */
function branch(rows: Row[], prefix: string, depth: number): ReactNode {
  const here = rows.filter((r) => r.path.startsWith(prefix));
  const dirs = [...new Set(here.map((r) => r.path.slice(prefix.length)).filter((p) => p.includes("/")).map((p) => p.split("/")[0]))];
  return <>
    {dirs.map((d) => <Dir key={d} name={d} depth={depth}>{branch(rows, `${prefix}${d}/`, depth + 1)}</Dir>)}
    {here.filter((r) => !r.path.slice(prefix.length).includes("/")).map((r) => (
      <li key={r.path}>
        <button className="row file" onClick={r.open}>
          <span style={{ paddingLeft: 20 + depth * 24 }}><FileCode size={16} aria-hidden="true" />{r.path.slice(prefix.length)}</span>
          {r.note ? <span className="listed">{r.note}</span> : <span className="status">{r.status}</span>}
          <span>{r.lines}</span>
        </button>
      </li>
    ))}
  </>;
}

/** The design's file list: the source bar with Upload, then the tree. */
function Files({ name, rows, onUpload, children }: { name: string; rows: Row[]; onUpload?: (files: File[]) => void; children?: ReactNode }) {
  const [menu, setMenu] = useState(false);
  const add = (e: ChangeEvent<HTMLInputElement>) => {
    const list = Array.from(e.target.files ?? []);
    e.target.value = "";
    setMenu(false);
    if (list.length) onUpload!(list);
  };
  return (
    <>
      <h1 className="sr-only">{name}</h1>
      <div className="source-bar">
        <span><Laptop size={15} aria-hidden="true" />This computer</span>
        <div className="upload" onKeyDown={(e) => e.key === "Escape" && setMenu(false)}>
          <button aria-expanded={menu} onClick={() => (onUpload ? setMenu(!menu) : go("/projects/new"))}><Upload size={15} aria-hidden="true" />Upload</button>
          {menu && (
            <div className="upload-menu">
              <label>Folder<input type="file" className="sr-only" multiple onChange={add} {...{ webkitdirectory: "" }} /></label>
              <label>Files<input type="file" className="sr-only" multiple onChange={add} /></label>
            </div>
          )}
        </div>
      </div>
      {children}
      <div className="row head" aria-hidden="true"><span>Name</span><span>Status</span><span>Lines</span></div>
      <ul className="tree"><Dir name={name} depth={0}>{branch(rows, "", 1)}</Dir></ul>
    </>
  );
}

function RunSummary() {
  const s = useStore();
  const run = s.run!;
  const [error, setError] = useState<string | null>(null);
  const [usage, setUsage] = useState<AiUsage | null>(null);
  useEffect(() => { api.aiUsage(run.id).then(setUsage).catch(() => setUsage({ calls: [], status: "unavailable" })); }, [run.id, run.status]);
  const where = situation(run), state = status(run, s.view);
  const known = usage?.calls.filter((c) => c.total_tokens !== null) ?? [];
  const differs = findings(run).failed.length;
  const rows: Row[] = s.files.filter((f) => f.group === "original" || f.group === "modern").map((f) => ({
    path: f.group === "modern" ? `modernized/${f.path}` : f.path, lines: lineCount(f.text),
    status: differs > 0 && f.path === run.module_path ? `${differs} differences` : "",
    open: () => { s.openFile(f.key); go(`/workspace?run=${run.id}`); },
  }));
  return (
    <div className="scroll"><div className="overview">
      <Files name={run.name} rows={rows} onUpload={run.project_id == null ? undefined : (l) => void importPicked(run.project_id!, l).catch((e) => setError(failure(e)))}>
        {error && <p className="note tone-bad" role="alert">{error}</p>}
        <FailureNote run={run} />
        <StartTranslation />
      </Files>
      <details className="earlier"><summary>Run details, rules and AI usage</summary><div className="stack">
      <section>
        <p className={`tone-${state.tone}`}>{state.text}</p>
        <p>{where.title}. {where.explain}</p>
        <div className="row">
          <button className="btn small" onClick={() => go(`/workspace?run=${run.id}`)}>Open code</button>
          {run.project_id != null && <button className="btn small ghost" onClick={() => go(`/overview?project=${run.project_id}`)}>Open project</button>}
          <a className="btn small ghost" href={api.exportUrl(run.id)} download={`verishift-run-${run.id}.json`}>Export evidence</a>
        </div>
      </section>
      <section><RuleEvidence /></section>
      <section>
        <h3>AI usage</h3>
        {!usage ? <p className="note">Loading…</p> : <>
          {usage.status !== "recorded" && <p className="note tone-warn">Usage is {usage.status}: what is listed may be incomplete, and missing calls are not zero.</p>}
          <p>{usage.calls.length} recorded model calls.{known.length > 0 && ` ${known.reduce((n, c) => n + c.total_tokens!, 0)} tokens reported by ${known.length} of them.`}</p>
          {usage.calls.length > 0 && <table className="projects"><thead><tr><th>Operation</th><th>Model</th><th>Tokens</th><th>Outcome</th></tr></thead>
            <tbody>{usage.calls.map((c) => <tr key={c.id}><td>{c.operation}</td><td>{c.model ?? c.requested_model}</td><td>{c.total_tokens ?? "not reported"}</td><td>{c.outcome}</td></tr>)}</tbody></table>}
        </>}
      </section>
      </div></details>
    </div></div>
  );
}

function ProjectView({ id }: { id: number }) {
  const s = useStore();
  const [project, setProject] = useState<ProjectDetail | null>(null);
  const [files, setFiles] = useState<ProjectFiles | null>(null);
  const [deps, setDeps] = useState<Dependencies | null>(null);
  const [entry, setEntry] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [contents, setContents] = useState<Record<string, string>>({});

  const load = useCallback(async () => {
    try {
      const p = await api.project(id);
      setProject(p);
      setError(null);
      const snapshot = p.snapshots.reduce((n, x) => Math.max(n, x.id), 0);
      if (!snapshot) return;
      const f = await api.projectFiles(id, snapshot);
      setFiles(f);
      setEntry((e) => e || f.files.find((x) => x.entry_point)?.path || "");
    } catch (e) { setError(errorText(e)); }
  }, [id]);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => { markOpened(id); }, [id]);

  useEffect(() => {
    if (!files) return;
    let live = true;
    Promise.all(files.files.map(async (f) => [f.path, (await api.fileContent(id, f.path, files.snapshot.id)).content] as const))
      .then((all) => { if (live) setContents(Object.fromEntries(all)); }).catch(() => {});
    return () => { live = false; };
  }, [id, files]);

  const upload = (list: File[]) => importPicked(id, list).catch((e) => setError(failure(e)));

  const snapshot = files?.snapshot.id;
  useEffect(() => {
    setDeps(null);
    if (snapshot) api.dependencies(id, snapshot, entry || undefined).then(setDeps).catch((e) => setError(errorText(e)));
  }, [id, snapshot, entry]);

  if (!project) return <div className="empty"><p role={error ? "alert" : undefined}>{error ?? "Loading project"}</p></div>;
  const issues = deps?.module?.issues ?? deps?.issues ?? [];
  const blocked = deps?.module?.supported === false;
  return (
    <div className="scroll"><div className="overview">
      {error && <p className="note tone-bad" role="alert">{error}</p>}
      <Files name={project.name} onUpload={(l) => void upload(l)} rows={(files?.files ?? []).map((f) => ({
        path: f.path, note: f.entry_point ? "entry point" : "", lines: contents[f.path] === undefined ? undefined : lineCount(contents[f.path]),
        open: () => { wanted.path = f.path; go(`/workspace?project=${id}`); },
      }))}>
        {!files && <p className="note">No source imported yet.</p>}
      </Files>
      <details className="earlier"><summary>Dependencies, runs, checkpoints and import</summary><div className="stack">
        {files && <button className="btn" onClick={() => go(`/workspace?project=${id}`)}>Open in Code to analyze and convert</button>}
      {files && (
        <section className="live-form">
          <h3>Modernize</h3>
          <label>Entry program
            <select value={entry} onChange={(e) => setEntry(e.target.value)}>
              <option value="">Choose a program</option>
              {files.files.filter((f) => f.program_ids.length).map((f) => <option key={f.path} value={f.path}>{f.path}{f.entry_point ? " (entry point)" : ""}</option>)}
            </select>
          </label>
          {entry && deps?.module && <p className={`note ${blocked ? "tone-bad" : ""}`}>{deps.module.explanation} {deps.module.used_files.length > 0 && `Uses: ${deps.module.used_files.join(", ")}`}</p>}
          {!!deps?.edges.length && <table className="projects" aria-label="Dependencies">
            <thead><tr><th>Kind</th><th>From</th><th>Name</th><th>Resolved to</th><th>Status</th></tr></thead>
            <tbody>{deps.edges.map((e, n) => <tr key={n}><td>{e.kind}</td><td>{e.from}:{e.line}</td><td>{e.name}</td><td>{e.to.join(", ") || "none"}</td><td>{e.status}</td></tr>)}</tbody>
          </table>}
          {issues.length > 0 && <ul className="plain">{issues.map((i, n) => <li key={n} className={i.blocking ? "tone-bad" : "tone-warn"}>{i.path}:{i.line} {i.message}</li>)}</ul>}
          {entry && !blocked && <details><summary>Advanced: run with your own test cases and Python candidate</summary><RunForm key={entry} initial="existing" project={{ id, snapshot: files.snapshot.id, module: entry }} /></details>}
        </section>
      )}
      <section>
        <h3>Runs</h3>
        {!project.runs.length ? <p className="note">No runs yet.</p> : <table className="projects"><thead><tr><th>Name</th><th>Module</th><th>Status</th></tr></thead>
          <tbody>{project.runs.map((r) => <tr key={r.id}><td><button className="project-link" onClick={() => go(`/workspace?run=${r.id}`)}>{r.name}</button></td><td>{r.module_path}</td><td>{r.status}</td></tr>)}</tbody></table>}
      </section>
      {project.runs.length > 0 && <Checkpoints id={id} by={s.reviewer.trim() || "web"} />}
      <section><ImportForm projectId={id} onDone={() => void load()} /></section>
      </div></details>
    </div></div>
  );
}

/** A checkpoint records each run's candidate; restoring rolls them back as new versions. */
function Checkpoints({ id, by }: { id: number; by: string }) {
  const [list, setList] = useState<{ id: number; name: string; created_at: string }[]>([]);
  const [name, setName] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const lock = useRef(false);
  const load = useCallback(() => api.checkpoints(id).then(setList).catch((e) => setMessage(errorText(e))), [id]);
  useEffect(() => { void load(); }, [load]);
  const act = async (fn: () => Promise<string>) => {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    try { setMessage(await fn()); } catch (e) { setMessage(errorText(e)); }
    await load();
    lock.current = false;
    setBusy(false);
  };
  const restore = (checkpoint: number) => act(async () => {
    const detail = await api.checkpoint(id, checkpoint);
    const expected = Object.fromEntries(detail.entries.filter((e) => e.differs && e.current_candidate_sha256).map((e) => [String(e.run_id), e.current_candidate_sha256!]));
    const done = await api.restoreCheckpoint(id, checkpoint, { editor: by, expected_candidate_sha256s: expected });
    return `Restored ${done.restored.length} runs.${done.skipped.map((x) => ` Run ${x.run_id} skipped: ${x.reason}.`).join("")}`;
  });
  return (
    <section className="live-form">
      <h3>Checkpoints</h3>
      <div className="row">
        <input aria-label="Checkpoint name" value={name} onChange={(e) => setName(e.target.value)} placeholder="Checkpoint name" />
        <button className="btn small" disabled={busy || !name.trim()} onClick={() => void act(async () => { await api.createCheckpoint(id, name.trim(), by); setName(""); return "Checkpoint recorded."; })}>Record</button>
      </div>
      {message && <p className="note" role="status">{message}</p>}
      <ul className="plain">{list.map((c) => <li key={c.id} className="rule-line"><span>{c.name} · {new Date(c.created_at).toLocaleString()}</span><button className="btn small ghost" disabled={busy} onClick={() => void restore(c.id)}>Restore candidates</button></li>)}</ul>
    </section>
  );
}
