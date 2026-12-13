import { EvidencePage } from "../pages/EvidencePage";
import { RunWorkspace } from "../pages/RunWorkspace";
import { useRunSession } from "../lib/useRunSession";

/** Test hosts: the same wiring App uses, without the shell, so pages can be rendered with only fetch mocked. */
export function WorkspaceHost({ runId = 1, navigate = () => {}, tab = null, edit = false }: {
  runId?: number; navigate?: (h: string) => void; tab?: string | null; edit?: boolean;
}) {
  const session = useRunSession(runId);
  return <RunWorkspace runId={runId} session={session} navigate={navigate} initialTab={tab} startEditing={edit} />;
}

export function EvidenceHost({ runId = 1, navigate = () => {} }: { runId?: number; navigate?: (h: string) => void }) {
  const session = useRunSession(runId);
  return <EvidencePage runId={runId} session={session} navigate={navigate} />;
}
