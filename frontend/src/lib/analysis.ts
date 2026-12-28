/* What the backend's deterministic extraction found in one entry program and what is linked to it. */
import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { Dependencies, ModuleRules, Origin, ProjectFiles, Run, SourceRef } from "../api/types";
import { moduleLine, modulesOf } from "./bundle";
import { errorText, verificationOf } from "./runState";
import { casesOf, rulesOf, type Rule } from "./view";

export interface Source { name: string; files: ProjectFiles["files"]; contents: Record<string, string>; snapshot: number; entries: string[]; origins: Origin[] }
export interface Analysis { deps: Dependencies; report: ModuleRules }

/** The reading view stays up at least this long, so a fast answer is seen to have been read. */
export const MIN_READ_MS = 1200;
const sources = new Map<string, Source>();
const analyses = new Map<string, Analysis>();
export const clearAnalysis = () => { sources.clear(); analyses.clear(); };

export function useSource(project: number | null, snapshot?: number | null) {
  const key = `${project}/${snapshot ?? "latest"}`;
  const [state, set] = useState<{ key: string; source?: Source; error?: string }>({ key });
  useEffect(() => {
    if (project === null || sources.has(key)) return;
    let live = true;
    (async () => {
      const detail = await api.project(project);
      const id = snapshot ?? detail.snapshots.reduce((n, x) => Math.max(n, x.id), 0);
      if (!id) throw new Error("this project has no imported source yet");
      const { files, origins = [] } = await api.projectFiles(project, id);
      const contents = Object.fromEntries(await Promise.all(files.map(async (f) => [f.path, (await api.fileContent(project, f.path, id)).content] as const)));
      sources.set(key, { name: detail.name, files, contents, snapshot: id, origins, entries: files.filter((f) => f.entry_point).map((f) => f.path) });
      if (live) set({ key, source: sources.get(key) });
    })().catch((e) => { if (live) set({ key, error: errorText(e) }); });
    return () => { live = false; };
  }, [key]);
  return { source: sources.get(key), error: state.key === key ? state.error : undefined };
}

/** Reads every module given. Parsing only: no model is called. */
export function useAnalyses(project: number | null, snapshot: number | null, modules: string[]) {
  const key = project !== null && snapshot !== null && modules.length ? `${project}/${snapshot}/${modules.join("|")}` : null;
  const at = (m: string) => `${project}/${snapshot}/${m}`;
  const [state, set] = useState<{ key: string | null; error?: string; done?: boolean }>({ key });
  const [attempt, setAttempt] = useState(0);
  const found = key ? modules.map((m) => analyses.get(at(m))).filter((a): a is Analysis => !!a) : [];
  const complete = !!key && found.length === modules.length;
  useEffect(() => {
    if (!key || complete) return;
    let live = true;
    const shown = new Promise((r) => setTimeout(r, MIN_READ_MS));
    set({ key });
    Promise.all(modules.map(async (m) => {
      const [deps, report] = await Promise.all([api.dependencies(project!, snapshot!, m), api.moduleRules(project!, snapshot!, m)]);
      return [at(m), { deps, report }] as const;
    })).then(async (all) => {
      await shown;
      all.forEach(([k, v]) => analyses.set(k, v));
      if (live) set({ key, done: true });
    }).catch((e) => { if (live) set({ key, error: errorText(e) }); });
    return () => { live = false; };
  }, [key, attempt]);
  const error = state.key === key ? state.error : undefined;
  const again = () => { modules.forEach((m) => analyses.delete(at(m))); set({ key }); setAttempt((n) => n + 1); };
  return { analyses: complete ? found : [], error, reading: !!key && !complete && !error, again };
}

export interface StageRule extends Rule { label: string; title: string; refs: SourceRef[] }

const describe = (r: ModuleRules["rules"][number]) => (r.condition_text ? `${r.condition_text}: ${r.actions.join("; ")}` : r.actions.join("; ")) || r.kind.replace(/_/g, " ");

/** The extracted rules. Python anchors come from the translator's own rules that cover the same COBOL lines. */
export function stageRules(run: Run | null, found: Analysis[]): StageRule[] {
  const model = rulesOf(run);
  if (!found.length) return model.map((r) => ({ ...r, label: r.id, title: r.description, refs: [] }));
  // a program linked into two entries is read twice: keep one rule per source location
  const seen = new Map(found.flatMap((a) => a.report.rules).map((r) => [`${r.kind} ${r.source_refs.map((x) => `${x.path}:${x.start_line}-${x.end_line}`).join()} ${r.actions.join()}`, r]));
  return [...seen.values()].map((r, i) => {
    const cobol = r.lines;
    const python = [...new Set(model.filter((m) => m.cobol.some((n) => cobol.includes(n))).flatMap((m) => m.python))];
    const title = describe(r);
    return { id: r.id, label: `R-${String(i + 1).padStart(3, "0")}`, title, description: title, cobol, python, refs: r.source_refs, rule: model[0]?.rule ?? ({ id: r.id } as Rule["rule"]) };
  });
}

/** The narrowest Python anchor, when the translator covered several branches with one rule. */
export const pythonLocation = (run: Run | null, rule: Rule) =>
  rule.python.length && run?.python_source ? moduleLine(modulesOf(run.python_source), rule.python[0]) : null;

/** The run's extracted rules and the cases linked to each. */
export function useRuleCases(run: Run) {
  const { analyses } = useAnalyses(run.project_id ?? null, run.snapshot_id ?? null, run.module_path ? [run.module_path] : []);
  const rules = stageRules(run, analyses);
  // extracted rules have their own ids; cases are linked through the model's rules covering the same lines
  const linked = (id: string) => {
    const lines = rules.find((r) => r.id === id)?.cobol ?? [];
    const ids = new Set([id, ...rulesOf(run).filter((m) => m.cobol.some((n) => lines.includes(n))).map((m) => m.id)]);
    const found = new Set([...ids].flatMap((x) => casesOf(run, x)).map((c) => c.test_case_id));
    return (verificationOf(run)?.cases ?? []).filter((c) => found.has(c.test_case_id));
  };
  return { rules, linked };
}
