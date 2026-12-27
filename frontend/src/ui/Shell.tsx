import { useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { ChevronDown, FlaskConical, GitBranch, GitCommitHorizontal, PanelBottom, PanelLeft, PanelRight, Play, Settings2, Square } from "lucide-react";
import { Mark, Wordmark } from "./Brand";
import { ThemeToggle } from "./ThemeToggle";
import { ViewTabs } from "./ViewTabs";
import ProfileDropdown from "../components/kokonutui/profile-dropdown";
import { toggleTheme, useTheme } from "../theme";
import { api } from "../api/client";
import type { Project } from "../api/types";
import { lastOpened } from "../lib/opened";
import { pipelineStages } from "../lib/evidence";
import { useStore } from "../state/store";
import { go } from "../nav";
import { findings, status } from "../lib/view";

import "../styles/app.css";
import "../styles/assurance.css";
import "../styles/live.css";

const VIEWS = [["/overview", "Overview"], ["/workspace", "Code"], ["/assurance", "Assurance"], ["/review", "Review"]] as const;

export function Shell({ path, projectId, children }: { path: string; projectId: number | null; children: ReactNode }) {
  const s = useStore();
  const order: string[] = VIEWS.map(([p]) => p);
  const prev = useRef(path);
  const dir = useMemo(() => { const d = Math.sign(order.indexOf(path) - order.indexOf(prev.current)); prev.current = path; return d; }, [path]);
  const [menu, setMenu] = useState<"project" | "settings" | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const mode = useTheme();
  const [opened, setOpened] = useState<string | null>(null);
  useEffect(() => { setOpened(null); if (projectId !== null) api.project(projectId).then((p) => setOpened(p.name)).catch(() => {}); }, [projectId]);
  const query = s.runId !== null ? `?run=${s.runId}` : projectId !== null ? `?project=${projectId}` : "";
  const views = VIEWS.map(([p, label]) => [p + query, label] as const);
  const state = status(s.run, s.view);
  const issues = findings(s.run).failed.length;
  const wide = path === "/assurance" || path === "/workspace";
  const code = path === "/workspace";
  const blocked = !s.run ? "Open a run first." : s.busy ? "Another action is in progress." : s.running && s.run.status === "running" ? "The run is in progress."
    : s.unsaved ? "Save or discard your edit first." : !s.run.python_source?.trim() ? "There is no Python candidate yet."
     : s.offline ? "The backend cannot be reached." : null;

  const source = code && s.runId === null && projectId !== null;
  const verify = () => {
    if (s.run?.test_cases?.length) return void s.actions.reverify();
    s.set({ side: "actions", rightOpen: true });
    go(`/workspace${query}`);
  };
  const panel = (on: boolean, label: string, icon: ReactNode, click: () => void) => (
    <button className="icon-btn" aria-pressed={on} aria-label={label} title={label} onClick={click}>{icon}</button>
  );
  const toggle = (m: "project" | "settings") => {
    if (m === "project" && menu !== m) api.projects().then(setProjects).catch(() => setProjects([]));
    setMenu(menu === m ? null : m);
  };
  const assurance = path === "/assurance";
  const run = s.run;
  const converted = !!run?.python_source?.trim();
  const candidate = run ? `v${run.candidate_version ?? 1} ${s.view?.candidate_sha256?.slice(0, 8) ?? "no candidate"}` : "";
  const name = run?.name ?? opened ?? "Projects";
  const file = (code && s.active.replace(/^[a-z]+\//, "")) || (run?.module_path ?? "");
  const language = file.endsWith(".py") ? "Python" : file.endsWith(".json") ? "JSON" : "COBOL";
  const sandbox = s.offline ? "Backend unreachable" : !s.health ? "Connecting" : s.health.docker.available ? "Sandbox: Docker" : "Sandbox: Docker unavailable";
  const stages = code && run ? pipelineStages(run, s.session?.decision ?? null) : null;
  const now = stages?.find((x) => x.state !== "completed");
  const person = s.reviewer.trim() || "Local reviewer";
  const panels = <>
    <span className="divider" />
    {panel(s.leftOpen, "Toggle explorer", <PanelLeft size={15} />, () => s.set({ leftOpen: !s.leftOpen }))}
    {panel(s.bottomOpen, "Toggle terminal", <PanelBottom size={15} />, () => s.set({ bottomOpen: !s.bottomOpen }))}
    {panel(s.rightOpen, "Toggle evidence panel", <PanelRight size={15} />, () => s.set({ rightOpen: !s.rightOpen }))}
  </>;
  const settingsMenu = menu === "settings" && (
    <div className="menu right">
      <label>Your name<input value={s.reviewer} maxLength={100} onChange={(e) => s.setReviewer(e.target.value)} placeholder="Recorded with edits and reviews" /></label>
      <label>Editor text size
        <select value={s.fontSize} onChange={(e) => s.set({ fontSize: Number(e.target.value) })}>{[12, 13, 14, 15, 16].map((n) => <option key={n}>{n}</option>)}</select>
      </label>
      <label>Wrap long lines<input type="checkbox" checked={s.wrap} onChange={(e) => s.set({ wrap: e.target.checked })} /></label>
    </div>
  );
  const settings = <div className="menu-wrap">{panel(menu === "settings", "Settings", <Settings2 size={15} />, () => toggle("settings"))}{settingsMenu}</div>;
  const account = <ProfileDropdown compact accounts={[{ id: "local", name: person, email: "This browser, no sign-in", initials: person.split(/\s+/).map((w) => w[0]).join("").slice(0, 2).toUpperCase() }]}
    theme={mode} onThemeChange={(t) => { if (t !== mode) toggleTheme(); }}
    items={[{ label: "All projects", onSelect: () => go("/projects") }, { label: "Reviewer name", value: s.reviewer.trim() || "not set", onSelect: () => setMenu("settings") }]}
    onSignOut={() => go("/")} className="vs-account" />;
  const cancel = run && s.running && <button className="as-btn" disabled={!!s.busy} onClick={s.actions.cancel}><Square size={11} />Cancel run</button>;
  const brand = <a className="brand" href="#/" aria-label="VeriShift home"><Mark /><Wordmark height={13} /></a>;

  return (
    <div className="shell">
      {wide ? (
        <header className="topbar as-top">
          <div className="top-left">
            {brand}
            <button className="as-project" onClick={() => go("/projects")} title="All projects and runs">
              {name}{run && <small><GitBranch size={10} />Run {run.id} <GitCommitHorizontal size={11} />{s.view?.candidate_sha256?.slice(0, 8) ?? "none"}</small>}
            </button>
          </div>
          <ViewTabs route={path + query} views={views} badge={issues > 0 && <span className="as-chip bad"> {issues} Issues</span>} />
          <div className="top-actions">
            <span className="as-sandbox" data-off={s.offline || !s.health?.docker.available} title={s.health?.docker.detail}>{sandbox}</span>
            {cancel}
            {(run || source) && <button title={blocked ?? "Run the current candidate and tests again"} aria-label="Run Verification" className={code ? "as-btn" : "as-btn primary"} disabled={!!blocked} onClick={verify}><Play size={12} />{code ? "Run Verification" : "Run Full Verification"}</button>}
            {run && (assurance || converted) && <button title="Mutation testing runs as part of verification" aria-label="Run Mutation Testing" className="as-btn" disabled={!!blocked} onClick={verify}><FlaskConical size={13} /><span>Run Mutation Testing</span></button>}
            <ThemeToggle />
            {code && (run || source) && panels}
            {code ? settings : <div className="menu-wrap">{settingsMenu}</div>}
            {account}
          </div>
        </header>
      ) : (
        <header className="topbar">
          <div className="top-left">
            {brand}
            <div className="menu-wrap">
              <button className="project" aria-expanded={menu === "project"} onClick={() => toggle("project")}>{name}<ChevronDown size={13} /></button>
              {menu === "project" && (
                <div className="menu">
                  {projects.map((p) => <button key={p.id} aria-current={p.id === (run?.project_id ?? projectId)} onClick={() => { setMenu(null); go(`/overview?project=${p.id}`); }}>{p.name}<small>{lastOpened(p.id)}</small></button>)}
                  <button onClick={() => { setMenu(null); go("/projects"); }}>All projects</button>
                  <button onClick={() => { setMenu(null); go("/projects/new"); }}>New project</button>
                </div>
              )}
            </div>
          </div>
          <ViewTabs route={path + query} views={views} />
          <div className="top-actions">
            <span className="sim-flag" title={s.health?.docker.detail}>{sandbox}</span>
            {cancel}
            {run && <button className="btn small" disabled={!!blocked} title={blocked ?? undefined} onClick={verify}><Play size={12} />{run.verification && !s.view?.stale ? "Re-verify" : "Verify"}</button>}
            {run && <button className="btn small ghost" disabled={!!blocked} title="Mutation testing runs as part of verification" onClick={verify}>Mutation test</button>}
            <span className="divider" />
            <ThemeToggle />
            {settings}
            {account}
          </div>
        </header>
      )}
      {s.offline && <p className="banner bad" role="alert">The backend cannot be reached. What is shown may be out of date.</p>}
      {s.error && <p className="banner bad" role="alert">This run could not be loaded: {s.error}. <button className="link" onClick={() => void s.reload()}>Retry</button></p>}
      {s.notice && <p className={`banner ${s.notice.tone}`} role="status">{s.notice.text} <button className="link" onClick={() => s.setNotice(null)}>Dismiss</button></p>}
      <main className="screen" style={{ "--dir": dir } as CSSProperties}>
        {path === "/overview" || source || s.run ? children : (
          <div className="empty">
            {s.runId !== null ? <p>{s.error ? "Nothing to show." : "Loading run"}</p> : <>
              <h2>No run open</h2>
              <p>Start a modernization from a project, or open an earlier run.</p>
              <button className="btn" onClick={() => go("/projects")}>Projects and runs</button>
            </>}
          </div>
        )}
      </main>
      {wide ? (
        <footer className="statusbar">
          <span><GitBranch size={11} /> {run ? `Run ${run.id} · Candidate ${candidate}` : "No candidate yet"}</span>
          <span className="grow">{file}</span>
          {stages && <span>{now ? `${now.label}: ${now.state}` : "All stages complete"}</span>}
          {s.busy && <span>{s.busy}…</span>}
          <span>VeriShift</span><span>COBOL → Python</span><span>{s.running && run ? (converted ? "Running verification" : "Converting") : sandbox}</span>
          <span className={`tone-${state.tone}`}>{source ? "Not converted yet" : state.text}</span>
        </footer>
      ) : (
        <footer className="statusbar">
          <span className={`tone-${state.tone}`}>{state.text}</span>
          {run && <span>Candidate {candidate}</span>}
          <span className="grow">{file}</span>
          {s.busy && <span>{s.busy}…</span>}
          <span>{language}</span>
          <span>{sandbox}</span>
        </footer>
      )}
    </div>
  );
}
