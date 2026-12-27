import { lazy, Suspense, useLayoutEffect } from "react";
import { setPageDefault } from "./theme";
import { useRoute } from "./nav";
import { StoreProvider } from "./state/store";
import { Landing, Docs } from "./pages/Landing";
import { Shell } from "./ui/Shell";
import { Hub } from "./pages/Hub";
import { Overview } from "./pages/Overview";

// Monaco stays out of the landing page bundle.
const SourceWorkspace = lazy(() => import("./pages/SourceWorkspace").then((m) => ({ default: m.SourceWorkspace })));
const Workspace = lazy(() => import("./pages/Workspace").then((m) => ({ default: m.Workspace })));
const Assurance = lazy(() => import("./pages/Assurance").then((m) => ({ default: m.Assurance })));
const Review = lazy(() => import("./pages/Review").then((m) => ({ default: m.Review })));

export function App() {
  const { path, run, project } = useRoute();
  useLayoutEffect(() => setPageDefault(["/", "/docs", "/assurance", "/workspace"].includes(path) ? "light" : "dark"), [path]);
  if (path === "/docs") return <Docs />;
  if (path === "/projects" || path === "/projects/new") return <Hub creating={path === "/projects/new"} />;
  if (!["/overview", "/workspace", "/assurance", "/review"].includes(path)) return <Landing />;
  return (
    <StoreProvider runId={run}>
      <Shell path={path} projectId={project}>
        <Suspense fallback={<div className="loading">Loading</div>}>
          {path === "/overview" ? <Overview projectId={project} />
            : path === "/workspace" ? (run === null && project !== null ? <SourceWorkspace key={project} projectId={project} /> : <Workspace />) : path === "/assurance" ? <Assurance /> : <Review />}
        </Suspense>
      </Shell>
    </StoreProvider>
  );
}
