import { useEffect, useState } from "react";
import { Columns2, FileDiff, Maximize, Square } from "lucide-react";
import { useStore, type Mode } from "../state/store";
import { Splitter, useSize } from "../ui/Splitter";
import { Explorer } from "../ide/Explorer";
import { EditorArea } from "../ide/EditorArea";
import { SidePanel } from "../ide/SidePanel";
import { BottomPanel } from "../ide/BottomPanel";
import { cobolLocation } from "../lib/view";
import { stageRules, useAnalyses, type StageRule } from "../lib/analysis";
import { modulesOf, moduleLine } from "../lib/bundle";
import { AnalysisRun, Progress, RuleChips } from "../ide/Flow";
import { api } from "../api/client";
import { MUTATING, counted, stageOf } from "../lib/live";
import { stageLabel } from "../lib/runState";
import "../styles/workflow.css";

export function Workspace() {
  const s = useStore();
  const w = window.innerWidth;
  const [left, setLeft] = useSize("vs.left", () => Math.max(224, w * 0.17), 180, 420);
  const [right, setRight] = useSize("vs.right", () => w * 0.23, 260, 560);
  const [bottom, setBottom] = useSize("vs.bottom", () => window.innerHeight * 0.18, 90, 480);
  const run = s.run!;
  const [project, setProject] = useState<string | null>(null);
  useEffect(() => { if (run.project_id != null) api.project(run.project_id).then((p) => setProject(p.name)).catch(() => {}); }, [run.project_id]);
  const { analyses, error, reading, again } = useAnalyses(run.project_id ?? null, run.snapshot_id ?? null, run.module_path ? [run.module_path] : []);
  const rules = stageRules(run, analyses);
  const extraction = { rules, reading, error, again, notes: analyses.flatMap((a) => a.report.limitations), parsed: !!run.module_path };
  const translating = !run.python_source && (run.status === "running" || (run.status === "pending" && run.progress?.stage === "queued"));

  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey)) return;
      if (e.key === "b") { e.preventDefault(); s.set((p) => ({ leftOpen: !p.leftOpen })); }
      if (e.key === "j") { e.preventDefault(); s.set((p) => ({ bottomOpen: !p.bottomOpen })); }
    };
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, [s.set]);

  const select = (r: StageRule) => {
    if (s.rule === r.id) return s.set({ rule: null });
    s.set({ rule: r.id, ...(run.python_source ? { mode: "compare" as const } : {}) });
    if (r.python.length && run.python_source && !s.unsaved) {
      const at = moduleLine(modulesOf(run.python_source), r.python[0]);
      s.openFile(`modern/${at.path}`, at.line);
    }
    const at = r.refs[0] ? { path: r.refs[0].path, line: r.refs[0].start_line } : cobolLocation(run.source_map, r.cobol[0] ?? 1);
    s.openFile(`original/${at.path}`, at.line);
  };
  const entry = s.files.find((f) => f.group === "original" && f.role === "entry_point") ?? s.files.find((f) => f.group === "original");
  const focused = !s.leftOpen && !s.rightOpen;
  const modeButton = (m: Mode, label: string, Icon: typeof Square) => (
    <button aria-pressed={run.python_source ? s.mode === m : m === "single"} disabled={!run.python_source && m !== "single"} onClick={() => s.set({ mode: m })}><Icon size={13} />{label}</button>
  );
  const converted = !!run.python_source?.trim();
  const stage = stageOf(run);
  const testing = converted && run.status === "running";
  const share = run.progress?.total ? (run.progress.completed ?? 0) / run.progress.total : 0;
  const [value, label] = testing ? [share, `${MUTATING.includes(stage) ? "Mutation testing" : "Verifying"} ${counted(run)}`.trim()] : translating ? [0.95, "Converting to Python"] : converted ? [1, "Conversion complete"]
    : run.status === "failed" ? [2 / 3, "Conversion failed"] : [2 / 3, "Ready for conversion"];
  const path = s.files.find((f) => f.key === s.active)?.path ?? run.module_path ?? "";
  return (
    <div className="ide wf">
      {s.leftOpen && <>
        <aside className="pane" style={{ width: left }}><h2 className="wf-title">Repo Explorer</h2><Explorer /></aside>
        <Splitter axis="x" dir={1} size={left} onSize={setLeft} label="Resize explorer" />
      </>}
      <div className="center">
        <div className="wf-head">
          <p>{[project ?? run.name, ...path.split("/").slice(0, -1)].join(" / ")} / <b>{path.split("/").pop()}</b></p>
          <div className="wf-modes">{modeButton("single", "Single", Square)}{modeButton("compare", "Side by Side", Columns2)}{modeButton("diff", "Diff", FileDiff)}</div>
          <button className="as-btn" aria-pressed={focused} onClick={() => s.set({ leftOpen: focused, rightOpen: focused })}><Maximize size={13} />{focused ? "Show Panels" : "Focus Code"}</button>
        </div>
        <Progress value={value} label={label} busy={run.status === "running"} />
        {converted && s.mode === "compare" && <RuleChips rules={rules} selected={s.rule} onSelect={select} />}
        {translating && entry
          ? <AnalysisRun code={entry.text} filename={entry.path} message={run.progress?.stage === "queued" || !run.progress ? "Waiting for the translator." : stageLabel(run.progress.stage)} />
          : <EditorArea rules={rules} />}
        {s.bottomOpen && <>
          <Splitter axis="y" dir={-1} size={bottom} onSize={setBottom} label="Resize terminal" />
          <div style={{ height: bottom }} className="bottom-wrap"><BottomPanel /></div>
        </>}
      </div>
      {s.rightOpen && <>
        <Splitter axis="x" dir={-1} size={right} onSize={setRight} label="Resize evidence panel" />
        <aside className="pane" style={{ width: right }}><h2 className="wf-title">Extraction &amp; Understanding Engine</h2><SidePanel extraction={extraction} onRule={select} /></aside>
      </>}
    </div>
  );
}
