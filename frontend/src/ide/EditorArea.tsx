import { useEffect, useState } from "react";
import { X } from "lucide-react";
import { DiffEditor } from "@monaco-editor/react";
import { useStore, type FileEntry } from "../state/store";
import { CodeEditor, editorOptions } from "./CodeEditor";
import { marksFor } from "./marks";
import type { StageRule } from "../lib/analysis";
import { useTheme } from "../theme";
import { modulesOf } from "../lib/bundle";

export function EditorArea({ rules }: { rules: StageRule[] }) {
  const s = useStore();
  const theme = useTheme();
  const run = s.run!;
  const originals = s.files.filter((f) => f.group === "original");
  const modern = s.files.filter((f) => f.group === "modern");
  const entry = (list: FileEntry[]) => list.find((f) => f.role === "entry_point") ?? list[0];
  const active = s.files.find((f) => f.key === s.active) ?? entry(modern) ?? entry(originals);
  const [left, setLeft] = useState("");
  const [right, setRight] = useState("");
  useEffect(() => {
    if (active?.group === "original") setLeft(active.key);
    if (active?.group === "modern") setRight(active.key);
  }, [active?.key, active?.group]);
  const cobol = originals.find((f) => f.key === left) ?? entry(originals);
  const python = modern.find((f) => f.key === right) ?? entry(modern);
  const comparable = (active?.group === "original" || active?.group === "modern") && !!cobol && !!python;
  const mode = comparable ? s.mode : "single";
  const running = run.status === "running";

  const editor = (f: FileEntry) => (
    <CodeEditor
      path={`run-${run.id}/${f.key}`} value={f.text} language={f.lang} readOnly={f.group !== "modern" || running}
      fontSize={s.fontSize} wrap={s.wrap}
      onChange={f.group === "modern" ? (v) => s.editModule(f.path, v) : undefined}
      marks={marksFor(f.key, run, s.rule, s.unsaved, mode === "compare", rules)}
      reveal={s.focus?.key === f.key ? s.focus : null}
    />
  );
  const picker = (label: string, list: FileEntry[], value: FileEntry, choose: (key: string) => void) => (
    <select aria-label={label} value={value.key} onChange={(e) => choose(e.target.value)}>{list.map((f) => <option key={f.key} value={f.key}>{f.path}</option>)}</select>
  );
  // the first stored version of the module that is open, to compare the current text with
  const first = s.session?.versions?.versions[0];
  const before = first && python ? modulesOf(first.python_source).find((m) => m.path === python.path)?.text ?? "" : "";

  return (
    <section className="editor-area" aria-label="Editor">
      <div className="tabs" role="tablist">
        {s.tabs.map((key) => {
          const f = s.files.find((x) => x.key === key);
          return f && (
            <div key={key} className="tab" data-on={key === active?.key}>
              <button role="tab" aria-selected={key === active?.key} onClick={() => s.set({ active: key })}>
                <span className={`ext ext-${f.path.split(".").pop()}`}>{f.path.split(".").pop()}</span>{f.path.split("/").pop()}
                {f.group === "modern" && s.unsaved && <i className="dirty" title="Unsaved edit">*</i>}
              </button>
              <button className="tab-x" aria-label={`Close ${f.path}`} onClick={() => s.closeTab(key)}><X size={11} /></button>
            </div>
          );
        })}
      </div>
      {s.unsaved && (
        <div className="crumbs" role="status">
          <span>{s.draftStale ? "The stored candidate changed since you began editing; saving will be refused." : "Unsaved edit. Evidence shown belongs to the stored candidate."}</span>
          <div className="modes">
            <button className="btn small" disabled={!!s.busy || running} onClick={s.actions.save}>Save candidate</button>
            <button className="btn small ghost" disabled={!!s.busy} onClick={s.actions.discard}>Discard edit</button>
          </div>
        </div>
      )}
      <div className="editors">
        {!active && <div className="empty"><p>Open a file from the explorer.</p></div>}
        {active && mode === "single" && <div className="ed">{editor(active)}</div>}
        {mode === "compare" && <>
          <div className="ed"><div className="ed-head"><span>COBOL original {picker("COBOL file", originals, cobol!, setLeft)}</span><small>read only</small></div>{editor(cobol!)}</div>
          <div className="ed"><div className="ed-head"><span>Python candidate v{run.candidate_version ?? 1} {picker("Python module", modern, python!, setRight)}</span><small>{running ? "locked while running" : "editable"}</small></div>{editor(python!)}</div>
        </>}
        {mode === "diff" && (
          <div className="ed">
            <div className="ed-head">{python!.path}: version {first?.version ?? "–"} compared with the current candidate</div>
            <DiffEditor
              key={`${run.id}-${python!.key}-${s.view?.candidate_sha256}`} original={before} modified={python!.text} language="python" theme={`verishift-${theme}`}
              originalModelPath={`run-${run.id}/diff-v1/${python!.path}`} modifiedModelPath={`run-${run.id}/diff-${s.view?.candidate_sha256}/${python!.path}`}
              keepCurrentOriginalModel keepCurrentModifiedModel
              onMount={(d) => { d.getModel()?.modified.setValue(python!.text); }}
              options={{ ...editorOptions(s.fontSize, s.wrap), readOnly: true, renderSideBySide: true }}
            />
          </div>
        )}
      </div>
    </section>
  );
}
