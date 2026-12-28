import type { Run, VersionList } from "../api/types";

const ORIGIN: Record<string, string> = {
  supplied: "Externally supplied Python",
  pipeline: "Translated by VeriShift",
  edit: "Edited by a person",
  repair: "AI-proposed repair, applied by a person",
  restore: "Restored earlier version",
};
const CLIENT: Record<string, string> = { studio: "Studio", github: "GitHub", vscode: "VS Code" };

/** Who wrote the current candidate, from the recorded version history. Null when it is not recorded. */
export function candidateOrigin(versions: VersionList | null): string | null {
  const current = versions?.versions.find((v) => v.version === versions.current_version);
  return current ? ORIGIN[current.origin] ?? `Changed through the API (${current.origin})` : null;
}

/** Where the run says it was submitted from. The client reports it; the server does not check it. */
export const submittedFrom = (run: Run) => (run.submitted_from ? CLIENT[run.submitted_from] ?? run.submitted_from : null);
