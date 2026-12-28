/* Code before there is a run: the imported repository, its extracted rules, and the button that starts conversion. */
import { useEffect, useState } from "react";
import { Columns2, FileDiff, Maximize, Square, X } from "lucide-react";
import { api } from "../api/client";
import { useStore } from "../state/store";
import { stageRules, useAnalyses, useSource, type StageRule } from "../lib/analysis";
import { errorText, SETUP } from "../lib/runState";
import { markOpened, wanted } from "../lib/opened";
import { go } from "../nav";
import { CodeEditor } from "../ide/CodeEditor";
import { AnalysisRun, Extraction, Ingested, Progress, useFollowStep } from "../ide/Flow";
import { Tree } from "../ide/Explorer";
import { Terminal } from "../ide/BottomPanel";
import type { SideTab } from "../state/store";
import { Splitter, useSize } from "../ui/Splitter";
import { RunForm, type RunMode } from "../ui/RunForm";
import "../styles/workflow.css";

export function SourceWorkspace({ projectId }: { projectId: number }) {
  const s = useStore();
  const w = window.innerWidth;
  const [left, setLeft] = useSize("vs.left", () => Math.max(224, w * 0.17), 180, 420);
  const [right, setRight] = useSize("vs.right", () => w * 0.23, 260, 560);
  const { source, error: loadError } = useSource(projectId);
  const [chosen, setChosen] = useState<string | null>(null);
  const entry = chosen ?? source?.entries[0] ?? null;
  // every entry program is read at once; choosing one only sets what will be converted
  const modules = source?.entries.length ? source.entries : entry ? [entry] : [];
  const { analyses, error, reading, again } = useAnalyses(projectId, source?.snapshot ?? null, modules);
  const analysis = analyses[modules.indexOf(entry ?? "")];
  const [open, setOpen] = useState<string | null>(wanted.path);
  useEffect(() => { wanted.path = null; }, []);
  const [rule, setRule] = useState<{ id: string; path: string; from: number; to: number; n: number } | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [mode, setMode] = useState<RunMode>("modernize");
  const [bottom, setBottom] = useSize("vs.bottom", () => window.innerHeight * 0.18, 90, 480);
  useEffect(() => { markOpened(projectId); }, [projectId]);

  const pane = useFollowStep(`${s.side}|${reading}|${sending}|${!!analysis}`);
  if (!source) return <div className="empty"><p role={loadError ? "alert" : undefined}>{loadError ?? "Loading the repository"}</p></div>;
  const rules = stageRules(null, analyses);
  const path = rule?.path ?? open ?? entry ?? source.files[0]?.path ?? "";
  const lines = Object.values(source.contents).reduce((n, t) => n + t.trimEnd().split("\n").length, 0);
  const module = analysis?.deps.module;
  const used = module?.used_files ?? [];
  const outside = source.files.filter((f) => !used.includes(f.path)).map((f) => f.path);
  const noTranslator = s.health?.translation?.available === false;
  const select = (r: StageRule) => { const at = r.refs[0]; if (at) setRule({ id: r.id, path: at.path, from: at.start_line, to: at.end_line, n: (rule?.n ?? 0) + 1 }); };

  const convert = async () => {
    setSending(true);
    setFailed(null);
    try {
      const run = await api.createRun({ name: `${source.name}: ${entry!.split("/").pop()}`, project_id: projectId, snapshot_id: source.snapshot, module_path: entry! });
      await api.translate(run.id, false);
      go(`/workspace?run=${run.id}`);
    } catch (e) { setFailed(errorText(e)); setSending(false); }
  };

  const focused = !s.leftOpen && !s.rightOpen;
  const log = [
    { text: "$ verishift analyze", tone: "cmd" },
    ...(reading ? [{ text: `Reading ${modules.join(", ")}`, tone: "dim" }] : []),
    ...rules.map((r) => ({ text: `Business rule extracted: ${r.label} ${r.title} (${r.refs.map((x) => `${x.path}:${x.start_line}`).join(", ")})`, tone: "ok" })),
    ...(analysis ? [{ text: "Analysis complete. Ready for Python conversion.", tone: "ok" }] : []),
    ...(sending ? [{ text: "$ verishift convert --target python", tone: "cmd" }] : []),
    ...(failed ? [{ text: failed, tone: "bad" }] : []),
  ];
  const tabs: [SideTab, string][] = [["actions", "Actions"], ["evidence", "Evidence"], ["findings", "Findings"], ["review", "Review"]];
  return (
    <div className="ide wf">
      {s.leftOpen && <>
        <aside className="pane" style={{ width: left }}>
          <h2 className="wf-title">Repo Explorer</h2>
          <Tree active={path} onOpen={(p) => { setRule(null); setOpen(p); }}
            files={source.files.map((f) => ({ key: f.path, path: f.path, group: "original" as const, text: source.contents[f.path], role: f.entry_point ? "entry_point" : undefined }))} />
        </aside>
        <Splitter axis="x" dir={1} size={left} onSize={setLeft} label="Resize explorer" />
      </>}
      <div className="center">
        <div className="wf-head">
          <p>{[source.name, ...path.split("/").slice(0, -1)].join(" / ")} / <b>{path.split("/").pop()}</b></p>
          <div className="wf-modes">
            <button aria-pressed><Square size={13} />Single</button>
            <button disabled><Columns2 size={13} />Side by Side</button>
            <button disabled><FileDiff size={13} />Diff</button>
          </div>
          <button className="as-btn" aria-pressed={focused} onClick={() => s.set({ leftOpen: focused, rightOpen: focused })}><Maximize size={13} />{focused ? "Show Panels" : "Focus Code"}</button>
        </div>
        <Progress busy={reading || sending} value={sending ? 0.95 : analysis ? 2 / 3 : 1 / 3} label={sending ? "Converting to Python" : analysis ? "Ready for conversion" : reading ? "Extracting rules" : entry ? "Extraction stopped" : "Choose an entry program"} />
        {reading
          ? <AnalysisRun code={source.contents[entry!]} filename={entry!} message="Reading the COBOL to extract its business rules." />
          : <section className="editor-area" aria-label="Editor"><div className="editors"><div className="ed">
              <CodeEditor path={`project-${projectId}/${source.snapshot}/${path}`} value={source.contents[path] ?? ""} language="cobol" readOnly fontSize={s.fontSize} wrap={s.wrap}
                marks={rules.flatMap((r) => r.refs.filter((x) => x.path === path).map((x) => ({ from: x.start_line, to: x.end_line, kind: r.id === rule?.id ? "rule-on" as const : "rule" as const, hover: `${r.label} ${r.title}` })))}
                reveal={rule && rule.path === path ? { line: rule.from, n: rule.n } : null} />
            </div></div></section>}
        {s.bottomOpen && <>
          <Splitter axis="y" dir={-1} size={bottom} onSize={setBottom} label="Resize terminal" />
          <div style={{ height: bottom }} className="bottom-wrap">
            <div className="bottom">
              <div className="bottom-tabs" role="tablist">
                {(["activity", "problems", "tests", "output"] as const).map((id) => <button key={id} role="tab" aria-selected={s.bottom === id} onClick={() => s.set({ bottom: id })}>{id === "activity" ? "Terminal" : id[0].toUpperCase() + id.slice(1)}</button>)}
                <button className="icon-btn" style={{ marginLeft: "auto" }} aria-label="Close panel" onClick={() => s.set({ bottomOpen: false })}><X size={13} /></button>
              </div>
              <div className="bottom-body">
                {s.bottom === "activity" ? <Terminal lines={log} onCommand={(name) => (name === "help" ? "status  clear" : name === "status" ? `${source.name}: ${rules.length} rules, not converted` : "Convert the repository first. Type help.")} />
                  : <p className="note">{s.bottom === "problems" ? "Nothing recorded yet." : s.bottom === "tests" ? "No test results recorded." : "No output recorded."}</p>}
              </div>
            </div>
          </div>
        </>}
      </div>
      {s.rightOpen && <>
      <Splitter axis="x" dir={-1} size={right} onSize={setRight} label="Resize evidence panel" />
      <aside className="pane" style={{ width: right }}>
        <h2 className="wf-title">Extraction &amp; Understanding Engine</h2>
        <div className="side">
        <div className="side-tabs" role="tablist" aria-label="Evidence and actions">
          {tabs.map(([id, label]) => <button key={id} role="tab" aria-selected={s.side === id} onClick={() => s.set({ side: id })}>{label}</button>)}
        </div>
        <div className="side-body" ref={pane}>{s.side !== "actions" ? <p className="note">Nothing to show until the repository is converted.</p> : <div className="wf-steps">
          <Ingested files={source.files.length} lines={lines} />
          {source.origins.slice(-1).map((o) => <p key={o.commit_sha} className="note">From <a href={`${o.repository}/tree/${o.commit_sha}`} target="_blank" rel="noreferrer">{o.repository.replace("https://github.com/", "")}</a> at {o.commit_sha.slice(0, 8)} ({o.ref}){o.skipped_count ? `; ${o.skipped_count} other files not imported` : ""}.</p>)}
          {entry && <Extraction rules={rules} reading={reading} error={error} notes={[...new Set(analyses.flatMap((a) => a.report.limitations))]} selected={rule?.id ?? null} onSelect={select} onAgain={again} active={reading} />}
          {!source.entries.length && !entry && (
            <section>
              {source.entries.length !== 1 && (
                <div className="live-form">
                  <label>{source.entries.length ? `${source.entries.length} entry programs. Each conversion covers one and the programs linked to it.` : "No entry program was detected. Choose a program."}
                    <select aria-label="Entry program" value={entry ?? ""} onChange={(e) => { setChosen(e.target.value || null); setRule(null); setOpen(null); }}>
                      {!source.entries.length && <option value="">Choose a program</option>}
                      {(source.entries.length ? source.entries : source.files.filter((f) => f.program_ids.length).map((f) => f.path)).map((p) => <option key={p}>{p}</option>)}
                    </select>
                  </label>
                </div>
              )}
            </section>
          )}
          {analysis && module && (
            <section data-active={!reading || undefined}>
              <h3>Step 3: Conversion readiness</h3>
              {source.entries.length !== 1 && (
                <div className="live-form">
                  <label>{source.entries.length ? `${source.entries.length} entry programs. Each conversion covers one and the programs linked to it.` : "No entry program was detected. Choose a program."}
                    <select aria-label="Entry program" value={entry ?? ""} onChange={(e) => { setChosen(e.target.value || null); setRule(null); setOpen(null); }}>
                      {!source.entries.length && <option value="">Choose a program</option>}
                      {(source.entries.length ? source.entries : source.files.filter((f) => f.program_ids.length).map((f) => f.path)).map((p) => <option key={p}>{p}</option>)}
                    </select>
                  </label>
                </div>
              )}
              <div className="wf-modes" role="group" aria-label="Mode">
                <button type="button" aria-pressed={mode === "modernize"} onClick={() => setMode("modernize")}>Modernize and verify</button>
                <button type="button" aria-pressed={mode === "existing"} onClick={() => setMode("existing")}>Verify existing Python</button>
              </div>
              <p>{!module.supported ? "This program cannot be converted or verified yet." : mode === "modernize" ? "Ready for Python translation." : "Ready for your Python candidate."}</p>
              <p className="note">Scope: {used.join(", ")}.</p>
              {analysis.deps.edges.some((e) => used.includes(e.from)) && <ul className="plain" aria-label="Module dependencies">
                {analysis.deps.edges.filter((e) => used.includes(e.from)).map((e) => <li key={`${e.from}:${e.line}:${e.name}`} className={e.status === "resolved" ? "" : "tone-bad"}>
                  {e.kind.toUpperCase()} {e.name}: {e.status === "resolved" ? e.to.join(", ") : e.status} <small>({e.from}:{e.line})</small>
                </li>)}
              </ul>}
              {outside.length > 0 && <p className="note tone-warn">Not in this conversion: {outside.join(", ")}.</p>}
              {module.issues.map((i) => <p key={i.code + i.line} className={`note ${i.blocking ? "tone-bad" : ""}`}>{i.path}:{i.line} {i.message}</p>)}
              {mode === "modernize" && noTranslator && <p className="note tone-bad" role="alert">The backend has no translator: {SETUP}.</p>}
              {failed && <p className="note tone-bad" role="alert">{failed}</p>}
              {mode === "modernize"
                ? <button className="as-btn primary wf-wide" disabled={sending || !module.supported || noTranslator} onClick={() => void convert()}>{sending ? "Converting..." : "Convert Repository to Python"}</button>
                : module.supported && <RunForm key={entry} only="existing" project={{ id: projectId, snapshot: source.snapshot, module: entry! }} />}
            </section>
          )}
        </div>}</div></div>
      </aside>
      </>}
    </div>
  );
}
