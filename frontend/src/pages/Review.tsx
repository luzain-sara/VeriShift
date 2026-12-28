import { useState } from "react";
import { DiffEditor } from "@monaco-editor/react";
import { RotateCcw } from "lucide-react";
import { useStore } from "../state/store";
import { editorOptions } from "../ide/CodeEditor";
import "../ide/monaco";
import { Decide } from "../ide/Decide";
import { RepairOutcome } from "../ide/SidePanel";
import { useTheme } from "../theme";
import { decisionLabel } from "../lib/evidence";
import { behaved, caseStates, describeStates, verificationOf } from "../lib/runState";
import { useRuleCases } from "../lib/analysis";
import { applyDiff } from "../lib/diff";

export function Review() {
  const s = useStore();
  const theme = useTheme();
  const run = s.run!;
  const [picked, setPicked] = useState<number | null>(null);
  const [inline, setInline] = useState(false);
  const list = s.session!.versions;
  const versions = list?.versions ?? [];
  const base = versions.find((v) => v.version === picked) ?? versions[0];
  const current = run.python_source ?? "";
  const [preview, setPreview] = useState(false);
  const proposal = s.session!.repairs.find((r) => r.status === "proposed" && r.diff);
  const showProposal = preview && !!proposal;
  const proposed = showProposal ? applyDiff(current, proposal!.diff!) : null;
  const asText = showProposal && proposed === null; // the diff does not fit this candidate: show it as written
  const { rules, linked: linkedCases } = useRuleCases(run);
  const v = verificationOf(run), stale = !!s.view?.stale;
  const idle = !s.busy && run.status !== "running" && !s.unsaved;
  const originals = s.files.filter((f) => f.group === "original");
  const results = (version: number) => (version !== list?.current_version ? "" : !v ? ", not verified" : `, ${describeStates(caseStates(run))}${s.session!.decision ? `, ${decisionLabel(s.session!.decision)}` : ""}`);
  return (
    <div className="review">
      <aside className="history">
        <h3>Version history</h3>
        {!list && <p className="note">Versions could not be loaded.</p>}
        <ol>{[...versions].reverse().map((v) => (
          <li key={v.version} data-on={v.version === base?.version}>
            <button onClick={() => { setPicked(v.version); setPreview(false); }}>
              <b>v{v.version}</b><span>{v.origin.replace(/_/g, " ")}</span><small>{new Date(v.created_at).toLocaleString()}{v.version === list?.current_version ? " · current" : ""}{results(v.version)}</small>
            </button>
            {v.version !== list?.current_version && <button className="btn small ghost" disabled={!!s.busy || run.status === "running" || s.unsaved} onClick={() => void s.actions.restore(v.version)}><RotateCcw size={11} />Roll back to v{v.version}</button>}
          </li>
        ))}</ol>
        <h3>Original</h3>
        {originals.map((f) => <p key={f.key} className="note">{f.path}, {f.text.trimEnd().split("\n").length} lines. Never modified.</p>)}
        <h3>Decisions</h3>
        <ul className="plain">{s.session!.reviews.map((r) => (
          <li key={r.id}>{r.target?.startsWith("system:") ? "Earlier decisions retired: inputs changed" : `${decisionLabel(r.decision)} by ${r.reviewer}`}{r.comment && !r.target?.startsWith("system:") ? `: ${r.comment}` : ""} <small>{new Date(r.created_at).toLocaleString()}</small></li>
        ))}</ul>
      </aside>

      <section className="diff-col">
        <div className="diff-head">
          <b>{showProposal ? "Current candidate → proposed change" : base ? `v${base.version} → current candidate` : "Current candidate"}</b>
          <span className="grow" />
          {proposal && <button className="seg" aria-pressed={preview} onClick={() => setPreview(!preview)}>Preview proposal</button>}
          {showProposal && <button className="btn small" disabled={!idle} onClick={() => { setPreview(false); void s.actions.applyRepair(proposal!.id); }}>Apply as new version</button>}
          <button className="seg" aria-pressed={!inline} onClick={() => setInline(false)}>Side by side</button>
          <button className="seg" aria-pressed={inline} onClick={() => setInline(true)}>Inline</button>
        </div>
        {!showProposal && base?.python_source === current && <p className="note pad">No changes between these two. {proposal ? "Preview the proposal to see the suggested change." : "Choose an earlier version to compare."}</p>}
        {showProposal && <p className="note pad">{proposal!.reason}</p>}
        {asText && <pre className="output">{proposal!.diff}</pre>}
        <div className="diff" style={asText ? { display: "none" } : undefined}>
          {base && <DiffEditor
            key={`${base.version}-${list?.current_candidate_sha256}-${proposed !== null}`} original={proposed !== null ? current : base.python_source} modified={proposed ?? current} language="python" theme={`verishift-${theme}`}
            originalModelPath={`run-${run.id}/review-${proposed !== null ? "current" : `v${base.version}`}.py`} modifiedModelPath={`run-${run.id}/review-${proposed !== null ? `proposal-${proposal!.id}` : list?.current_candidate_sha256}.py`}
            keepCurrentOriginalModel keepCurrentModifiedModel
            options={{ ...editorOptions(s.fontSize, s.wrap), readOnly: true, renderSideBySide: !inline, useInlineViewWhenSpaceIsLimited: false }}
          />}
        </div>
      </section>

      <aside className="verdict"><div className="scroll">
        <Decide />
        {s.session!.repairs.filter((r) => r.status === "applied").slice(-1).map((r) => <RepairOutcome key={r.id} repair={r} />)}
        {stale && <button className="btn small" disabled={!idle || !run.test_cases?.length} onClick={() => void s.actions.reverify()}>Re-run verification</button>}
        {v && rules.length > 0 && <>
          <h3>Rule results{stale && <span className="tone-warn">, stale</span>}</h3>
          <ul className={`plain${stale ? " is-stale" : ""}`}>{rules.map((r) => {
            const linked = linkedCases(r.id), bad = linked.filter(behaved).length, good = linked.filter((c) => c.verdict === "match").length;
            return <li key={r.id} className="rule-line"><span>{r.label} {r.title}</span><b className={bad ? "tone-bad" : !linked.length ? "" : good < linked.length ? "tone-warn" : "tone-ok"}>{!linked.length ? "none" : bad ? `${bad} differ` : good < linked.length ? "not executed" : "match"}</b></li>;
          })}</ul>
        </>}
      </div></aside>
    </div>
  );
}
