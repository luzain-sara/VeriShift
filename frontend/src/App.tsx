import { useEffect, useState } from "react";
import { api } from "./api/client";
import type { Health } from "./api/types";
import { RunsList } from "./pages/RunsList";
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

export function App() {
  const [hash, navigate] = useHash();
  const [health, setHealth] = useState<Health | null>(null);
  const [healthErr, setHealthErr] = useState(false);
  useEffect(() => { api.health().then(setHealth).catch(() => setHealthErr(true)); }, []);

  const m = hash.match(/^#\/runs\/(\d+)/);
  const copy = hash.match(/^#\/\?copy=(\d+)$/);
  return (
    <div className="app">
      <header className="top">
        <a href="#/" className="brand">VeriShift</a>
        <span className="muted">Verified AI modernization of legacy COBOL</span>
        <span className="health" aria-label="backend health">
          {healthErr ? <span className="badge status-failed">API unreachable</span>
            : !health ? "…"
            : health.docker.available ? <span className="badge docker">Docker sandbox available</span>
            : <span className="badge mock" title={health.docker.detail}>Docker unavailable — execution disabled</span>}
        </span>
      </header>
      <main>
        {m ? <RunWorkspace key={m[1]} runId={Number(m[1])} />
          : hash.startsWith("#/sample") ? <SampleView />
          : <RunsList key={hash} navigate={navigate} health={health} copyFrom={copy ? Number(copy[1]) : null} />}
      </main>
    </div>
  );
}
