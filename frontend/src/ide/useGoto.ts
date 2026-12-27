import { moduleLine, modulesOf } from "../lib/bundle";
import { cobolLocation, rulesOf } from "../lib/view";
import { useStore } from "../state/store";
import { go } from "../nav";

/** Opens source locations the backend named, mapped to the files they came from. */
export function useGoto() {
  const s = useStore();
  const show = (path: string) => { if (path !== "/workspace") go(`/workspace?run=${s.runId}`); };
  const python = (line: number, from = "/workspace") => {
    const at = moduleLine(modulesOf(s.run?.python_source ?? ""), line);
    s.openFile(`modern/${at.path}`, at.line);
    show(from);
  };
  const cobol = (line: number, from = "/workspace") => {
    const at = cobolLocation(s.run?.source_map, line);
    s.openFile(`original/${at.path}`, at.line);
    show(from);
  };
  /** Both sides of a rule. */
  const rule = (id: string, from = "/workspace") => {
    const r = rulesOf(s.run).find((x) => x.id === id);
    s.set({ rule: id, mode: "compare" });
    if (r?.python.length) python(r.python[0], from);
    if (r?.cobol.length) cobol(r.cobol[0], from);
    show(from);
  };
  return { python, cobol, rule };
}
