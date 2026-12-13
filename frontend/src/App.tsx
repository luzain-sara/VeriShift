import { useEffect, useMemo, useState } from "react";
import { api } from "./api/client";
import type { Health } from "./api/types";
import { ResourceViewer, type ResourceContent } from "./components/ResourceViewer";
import { Shell, type Route } from "./components/Shell";
import { exampleResources, runResources } from "./lib/resources";
import { useRunSession } from "./lib/useRunSession";
import { EvidencePage } from "./pages/EvidencePage";
import { Home } from "./pages/Home";
import { RunWorkspace } from "./pages/RunWorkspace";
import { SampleView } from "./pages/SampleView";

function useHash() {
  const [hash, setHash] = useState(window.location.hash || "#/");
  useEffect(() => {
    const f = () => setHash(window.location.hash || "#/");
    window.addEventListener("hashchange", f);
    return () => window.removeEventListener("hashchange", f);
  }, []);
  return [hash, (h: string) => { window.location.hash = h; }] as const;
}

export interface Parsed { path: string; query: URLSearchParams }
export function parseHash(hash: string): Parsed {
  const [path, qs = ""] = hash.replace(/^#/, "").split("?");
  return { path: path || "/", query: new URLSearchParams(qs) };
}

export function App() {
  const [hash, navigate] = useHash();
  const [health, setHealth] = useState<Health | null>(null);
  const [offline, setOffline] = useState(false);
  useEffect(() => { api.health().then(setHealth).catch(() => setOffline(true)); }, []);

  const { path, query } = parseHash(hash);
  const m = /^\/runs\/(\d+)(\/evidence)?\/?$/.exec(path);
  if (m) return <RunRoute key={m[1]} runId={Number(m[1])} evidencePage={!!m[2]} query={query} health={health} offline={offline} navigate={navigate} />;
  const route: Route = path.startsWith("/sample") ? "sample" : path === "/new" ? "new" : "home";
  return <StaticRoute route={route} health={health} offline={offline} navigate={navigate} copy={query.get("copy")} />;
}

function StaticRoute({ route, health, offline, navigate, copy }: {
  route: Route; health: Health | null; offline: boolean; navigate: (h: string) => void; copy: string | null;
}) {
  const [selected, setSelected] = useState<string | null>(null);
  const ex = useMemo(exampleResources, []);
  const content = selected ? ex.content(selected) : null;
  return (
    <>
      <Shell route={route} health={health} offline={offline} resources={ex.items} resourceTitle="Examples"
             selectedResource={selected} onResource={setSelected}>
        {route === "sample" ? <SampleView />
          : <Home key={copy ?? route} navigate={navigate} health={health} copyFrom={copy && /^\d+$/.test(copy) ? Number(copy) : null} focusForm={route === "new"} />}
      </Shell>
      {content && <ResourceViewer content={content} onClose={() => setSelected(null)} />}
    </>
  );
}

function RunRoute({ runId, evidencePage, query, health, offline, navigate }: {
  runId: number; evidencePage: boolean; query: URLSearchParams; health: Health | null; offline: boolean; navigate: (h: string) => void;
}) {
  const session = useRunSession(runId);
  const [selected, setSelected] = useState<string | null>(null);
  const res = useMemo(() => runResources(session.run, session.evidence), [session.run, session.evidence]);
  const content: ResourceContent | null = selected ? res.content(selected) : null;
  return (
    <>
      <Shell route={evidencePage ? "evidence" : "workspace"} health={health} offline={offline}
             run={session.run ? { id: session.run.id, name: session.run.name } : null}
             resources={res.items} resourceTitle="Run resources" selectedResource={selected} onResource={setSelected}>
        {evidencePage
          ? <EvidencePage runId={runId} session={session} navigate={navigate} />
          : <RunWorkspace runId={runId} session={session} navigate={navigate}
                          initialTab={query.get("tab")} startEditing={query.get("edit") === "1"} />}
      </Shell>
      {content && <ResourceViewer content={content} onClose={() => setSelected(null)} />}
    </>
  );
}
