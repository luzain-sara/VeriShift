import { api } from "../api/client";
import type { EvidenceView, Run } from "../api/types";
import type { ResourceContent } from "../components/ResourceViewer";
import type { ResourceItem } from "../components/Shell";
import { evidenceOf, mutationOf, verificationOf } from "./evidence";
import { EXAMPLE } from "./example";

/** Names the explorer shows are derived from the run's real content; nothing is listed that the backend did not return. */
/** Runs do not store a file name, so it is taken from the program's own PROGRAM-ID. */
export const cobolName = (run: Pick<Run, "cobol_source">) => `${programStem(run.cobol_source)}.cbl`;
export const pythonName = (run: Pick<Run, "cobol_source">) => `${programStem(run.cobol_source)}.py`;
const programStem = (src: string) => {
  const id = /PROGRAM-ID\.\s*([A-Za-z0-9-]+)/i.exec(src)?.[1];
  return id ? id.toLowerCase().replace(/-/g, "_") : "program";
};

export function exampleResources(): { items: ResourceItem[]; content: (id: string) => ResourceContent | null } {
  return {
    items: [
      { id: "ex-cobol", label: EXAMPLE.filename, icon: "cobol" },
      { id: "ex-tests", label: `Initial tests (${EXAMPLE.cases.length})`, icon: "tests" },
    ],
    content: (id) => id === "ex-cobol"
      ? { kind: "code", title: EXAMPLE.filename, language: "cobol", text: EXAMPLE.cobol, filename: EXAMPLE.filename, note: "Example data shipped with VeriShift. Not a run." }
      : id === "ex-tests"
        ? { kind: "tests", title: "Example initial tests", cases: EXAMPLE.cases, note: "Example data shipped with VeriShift. Not a run." }
        : null,
  };
}

export function runResources(run: Run | null, view: EvidenceView | null): { items: ResourceItem[]; content: (id: string) => ResourceContent | null } {
  if (!run) return { items: [], content: () => null };
  const ev = evidenceOf(run), ver = verificationOf(run), mut = mutationOf(run);
  const initial = (run.test_cases ?? []).filter((c) => c.origin !== "generated");
  const generated = ev?.generated_tests ?? [];
  const hasPy = !!run.python_source?.trim();
  const none = "Not available for this run.";
  const items: ResourceItem[] = [
    { id: "cobol", label: "Original COBOL", icon: "cobol" },
    { id: "python", label: "Generated Python", icon: "python", disabled: !hasPy, hint: hasPy ? undefined : "No Python candidate yet" },
    { id: "initial", label: `Initial tests (${initial.length})`, icon: "tests", disabled: initial.length === 0 },
    { id: "generated", label: `Generated tests (${generated.length})`, icon: "tests", disabled: generated.length === 0, hint: generated.length ? undefined : "No tests were generated" },
    { id: "evidence", label: "Evidence report", icon: "json", disabled: !ev, hint: ev ? undefined : none },
    { id: "verification", label: "Verification report", icon: "json", disabled: !ver, hint: ver ? undefined : none },
    { id: "mutation", label: "Mutation report", icon: "json", disabled: !mut, hint: mut ? undefined : none },
  ];
  return {
    items,
    content: (id) => {
      switch (id) {
        case "cobol": return { kind: "code", title: "Original COBOL", language: "cobol", text: run.cobol_source, filename: cobolName(run) };
        case "python": return hasPy ? { kind: "code", title: "Generated Python", language: "python", text: run.python_source!, filename: pythonName(run) } : null;
        case "initial": return { kind: "tests", title: "Initial tests", cases: initial };
        case "generated": return { kind: "tests", title: "Generated tests", cases: generated.map((g) => ({ ...g.case, id: g.case.id ?? g.id })) };
        case "evidence": return ev ? { kind: "json", title: "Evidence report", value: ev, href: api.exportUrl(run.id), note: view?.stale ? "This evidence is stale for the current candidate." : undefined } : null;
        case "verification": return ver ? { kind: "json", title: "Verification report", value: ver } : null;
        case "mutation": return mut ? { kind: "json", title: "Mutation report", value: mut } : null;
        default: return null;
      }
    },
  };
}
