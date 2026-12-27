import type { Run } from "../api/types";
import { moduleLine, modulesOf } from "../lib/bundle";
import { cobolLocation, findings } from "../lib/view";
import type { StageRule } from "../lib/analysis";
import type { Mark_ } from "./CodeEditor";

/** Rule links and surviving mutants as editor decorations. Python lines are only shown for the candidate
 *  the server mapped them to, so none while there is an unsaved edit. */
export function marksFor(key: string, run: Run, rule: string | null, unsaved: boolean, trace: boolean, rules: StageRule[]): Mark_[] {
  const out: Mark_[] = [];
  const modules = modulesOf(run.python_source ?? "");
  const mark = (at: { path: string; line: number }, group: string, kind: Mark_["kind"], hover: string) => {
    if (`${group}/${at.path}` === key) out.push({ from: at.line, to: at.line, kind, hover });
  };
  for (const r of rules) {
    if (!trace && r.id !== rule) continue;
    const kind = r.id === rule ? "rule-on" : "rule", hover = `${r.label}  ${r.title}`;
    if (r.refs.length) r.refs.forEach((x) => { if (key === `original/${x.path}`) out.push({ from: x.start_line, to: x.end_line, kind, hover }); });
    else r.cobol.forEach((n) => mark(cobolLocation(run.source_map, n), "original", kind, hover));
    if (!unsaved) r.python.forEach((n) => mark(moduleLine(modules, n), "modern", kind, hover));
  }
  if (!unsaved) for (const m of findings(run).survivors)
    mark(moduleLine(modules, m.line), "modern", "warn", `${m.id} survived: ${m.description}. A test gap, not a confirmed defect.`);
  return out;
}
