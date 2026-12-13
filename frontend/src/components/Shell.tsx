import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  BarChart3, FileCode2, FileJson, FileText, FlaskConical, FolderOpen, Home as HomeIcon, ListChecks, PlayCircle, PlusSquare,
  ShieldCheck, UserRound, X,
} from "lucide-react";
import type { Health } from "../api/types";
import { Logo } from "./Art";
import { RunsTable } from "./RunsTable";

export type Route = "home" | "new" | "workspace" | "evidence" | "sample";

export interface ResourceItem { id: string; label: string; icon: "cobol" | "python" | "tests" | "json"; disabled?: boolean; hint?: string }

const ICONS = { cobol: FileCode2, python: FileCode2, tests: ListChecks, json: FileJson };

declare const __APP_VERSION__: string | undefined;
const VERSION = typeof __APP_VERSION__ === "string" ? __APP_VERSION__ : null;

function HealthBadge({ health, offline }: { health: Health | null; offline: boolean }) {
  if (offline) return <span className="health" role="status"><span className="dot bad" />Backend offline</span>;
  if (!health) return <span className="health" role="status"><span className="dot" />Checking…</span>;
  return health.docker.available
    ? <span className="health" role="status"><span className="dot ok" />Docker: Connected</span>
    : <span className="health" role="status" title={health.docker.detail}><span className="dot warn" />Docker unavailable</span>;
}

export function Shell({ route, health, offline, run, resources, resourceTitle, onResource, selectedResource, children }: {
  route: Route; health: Health | null; offline: boolean;
  run?: { id: number; name: string } | null;
  resources: ResourceItem[]; resourceTitle: string;
  onResource: (id: string) => void; selectedResource: string | null;
  children: ReactNode;
}) {
  const [runsOpen, setRunsOpen] = useState(false);
  const closeRef = useRef<HTMLButtonElement>(null);
  const opener = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!runsOpen) return;
    closeRef.current?.focus();
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") setRunsOpen(false); };
    window.addEventListener("keydown", k);
    return () => { window.removeEventListener("keydown", k); opener.current?.focus(); };
  }, [runsOpen]);

  const cur = (r: Route) => (route === r ? ({ "aria-current": "page" } as const) : {});
  const base = run ? `#/runs/${run.id}` : null;
  return (
    <div className="shell">
      <header className="topbar">
        <a className="brand" href="#/" aria-label="VeriShift home"><Logo /><b>VeriShift</b></a>
        <div className="grow" />
        <div className="topbar-right">
          <HealthBadge health={health} offline={offline} />
          {VERSION && <span className="verlabel" aria-label="version">v{VERSION}</span>}
          <span className="profile-mark" aria-hidden="true"><UserRound size={23} /></span>
        </div>
      </header>
      <nav className="sidebar" aria-label="primary">
        <div className="nav-title">Workspace</div>
        <a className="navitem" href="#/" {...cur("home")}><HomeIcon size={17} aria-hidden="true" />Home</a>
        <a className="navitem" href="#/new" {...cur("new")}><PlusSquare size={17} aria-hidden="true" />New Modernization</a>
        <button ref={opener} type="button" className="navitem" aria-haspopup="dialog" aria-expanded={runsOpen} onClick={() => setRunsOpen(true)}>
          <PlayCircle size={17} aria-hidden="true" />Runs</button>

        {run && base && (
          <>
            <div className="nav-sep" />
            <div className="nav-title run">Current Run</div>
            <div className="nav-run"><span title={run.name} style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{run.name}</span><span className="tag">#R-{String(run.id).padStart(3, "0")}</span></div>
            <a className="navitem" href={base} {...cur("workspace")}><FileCode2 size={17} aria-hidden="true" />Modernization</a>
            <a className="navitem" href={`${base}?tab=results`}><ListChecks size={17} aria-hidden="true" />Verification</a>
            <a className="navitem" href={`${base}?tab=mutation`}><FlaskConical size={17} aria-hidden="true" />Mutation Analysis</a>
            <a className="navitem dark" href={`${base}/evidence`} {...cur("evidence")}><ShieldCheck size={17} aria-hidden="true" />Evidence &amp; Review</a>
          </>
        )}

        <div className="nav-sep" />
        <div className="nav-title">{resourceTitle}</div>
        <div className="resources" role="group" aria-label={resourceTitle}>
          {resources.map((r) => {
            const I = ICONS[r.icon];
            return (
              <button key={r.id} type="button" className="resource" disabled={r.disabled} title={r.hint}
                      aria-pressed={selectedResource === r.id} onClick={() => onResource(r.id)}>
                <I size={15} aria-hidden="true" /><span>{r.label}</span></button>
            );
          })}
        </div>
        <div className="sidebar-foot"><span className="sidebar-version">VeriShift {VERSION && `v${VERSION}`}</span>
          <a className="sample-link" href="#/sample"><BarChart3 size={14} aria-hidden="true" />Sample dashboards</a>
        </div>
      </nav>
      <main className="content" id="main">{children}</main>

      {runsOpen && (
        <>
          <div className="scrim" onClick={() => setRunsOpen(false)} />
          <aside className="drawer" role="dialog" aria-modal="true" aria-label="Run history">
            <header><h2>Runs</h2>
              <button ref={closeRef} type="button" className="iconbtn" aria-label="Close run history" onClick={() => setRunsOpen(false)}><X size={18} /></button></header>
            <div className="body"><RunsTable onOpen={() => setRunsOpen(false)} /></div>
          </aside>
        </>
      )}
    </div>
  );
}

export { FolderOpen, FileText };
