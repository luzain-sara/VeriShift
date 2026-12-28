import { useState, type ReactNode } from "react";
import { Activity, AlertTriangle, Check, ChevronDown, ChevronRight, ExternalLink, Filter, Info, Pencil, Printer, RefreshCw, Search, SlidersHorizontal } from "lucide-react";
import { useStore } from "../state/store";
import { cobolLocation, VERDICTS } from "../lib/view";
import { moduleLine, modulesOf } from "../lib/bundle";
import { useRuleCases, type StageRule } from "../lib/analysis";
import { AddCase, Proposals, Repair } from "../ide/SidePanel";
import { go } from "../nav";
import { gapRows, mutationOf, percent } from "../lib/evidence";
import { behaved, uncovered, verificationOf } from "../lib/runState";
import { useGoto } from "../ide/useGoto";
import "../styles/assurance.css";

const ALL = "";
type Tab = "differs" | "match" | "all";
type Group = "all" | "failed" | "passed";
const out = (text: string) => text.trimEnd() || "(no output)";

export function Assurance() {
  const s = useStore();
  const goto = useGoto();
  const run = s.run!;
  const [rule, setRule] = useState<string | null>(null);
  const [group, setGroup] = useState<Group>("all");
  const [query, setQuery] = useState("");
  const [failedFirst, setFailedFirst] = useState(false);
  const [tab, setTab] = useState<Tab>("differs");
  const [search, setSearch] = useState("");
  const [picked, setPicked] = useState("");
  const [menu, setMenu] = useState(false);
  const [open, setOpen] = useState(false);

  const v = verificationOf(run), m = mutationOf(run), c = m?.completeness;
  const { rules, linked: linkedCases } = useRuleCases(run);
  const badOf = (id: string) => linkedCases(id).filter(behaved).length;
  const matchOf = (id: string) => linkedCases(id).filter((x) => x.verdict === "match").length;
  const failed = (r: StageRule) => badOf(r.id) > 0;
  const passedRule = (r: StageRule) => linkedCases(r.id).length > 0 && matchOf(r.id) === linkedCases(r.id).length;

  const chosen = rule === ALL ? undefined : rules.find((r) => r.id === rule) ?? rules[0];
  const results = v?.cases ?? [];
  const linked = chosen ? linkedCases(chosen.id) : [];
  const cases = chosen && linked.length ? linked : results;
  const bad = cases.filter(behaved);
  const good = cases.filter((x) => x.verdict === "match").length;
  const unrun = cases.length - good - bad.length;
  const shownTab: Tab = tab === "differs" && !bad.length ? "all" : tab;
  const input = (id: string) => run.test_cases?.find((t) => t.id === id)?.stdin ?? "";
  const rows = cases
    .filter((x) => shownTab === "all" || (shownTab === "match" ? x.verdict === "match" : behaved(x)))
    .filter((x) => `${x.test_case_id} ${input(x.test_case_id)}`.toLowerCase().includes(search.toLowerCase()));
  const focus = cases.find((x) => x.test_case_id === picked) ?? bad[0] ?? cases[0];
  const matched = results.filter((x) => x.verdict === "match").length;
  const stale = !!s.view?.stale;
  const listed = rules
    .filter((r) => group === "all" || (group === "failed" ? failed(r) : passedRule(r)))
    .filter((r) => `${r.label} ${r.title}`.toLowerCase().includes(query.toLowerCase()))
    .sort((a, b) => (failedFirst ? badOf(b.id) - badOf(a.id) : 0));
  const failing = rules.filter(failed).length;
  const pct = results.length ? Math.floor((matched / results.length) * 100) : 0;
  const gaps = gapRows(run).filter((g) => !chosen || !g.mutant.rule_ids.length || g.mutant.rule_ids.includes(chosen.id));
  const idle = !s.busy && !s.unsaved && run.status !== "running";
  const canVerify = idle && !!run.python_source && !!run.test_cases?.length;
  const proposed = s.session!.repairs.find((r) => r.status === "proposed");
  const hasFix = bad.length > 0 || s.session!.repairs.length > 0;
  const cobolLine = chosen?.cobol[0], pyLine = chosen?.python[0];
  const pick = (id: string | null) => { setRule(id); setPicked(""); };
  const inspect = () => { s.set({ mode: "compare" }); if (pyLine) goto.python(pyLine, "/assurance"); else go(`/workspace?run=${run.id}`); };

  const sourceLines = (source: string, lines: number[]) => lines.map((n) => source.split("\n")[n - 1]?.trim()).filter(Boolean).slice(0, 4).join("\n");
  // rule lines count through the expanded source; show them as the files the reader has number them
  const cobolAt = (n: number) => cobolLocation(run.source_map, n);
  const pythonAt = (n: number) => moduleLine(modulesOf(run.python_source ?? ""), n);
  const code = (lines: number[], source: string, at_: (line: number) => { line: number }, show: (line: number) => void, note: ReactNode) => {
    const all = source.split("\n");
    const at = bad.length ? Math.max(0, lines.findIndex((n) => /COMPUTE|[^=!<>]=[^=]|\bIF\b|\bif /.test(all[n - 1] ?? ""))) : -1;
    return (
      <div className="as-code">
        {lines.map((n, i) => <button key={n} data-mark={i === at} onClick={() => show(n)}><i>{at_(n).line}</i><span>{all[n - 1] || " "}</span>{i === at && <em>{note}</em>}</button>)}
      </div>
    );
  };
  const span = (lines: number[], at: (n: number) => { line: number }) => (lines.length ? `(Lines ${at(lines[0]).line}–${at(lines[lines.length - 1]).line})` : "");
  const badge = (id: string) => {
    const linked = linkedCases(id), n = badOf(id);
    return stale ? <span className="as-chip warn">stale</span> : !linked.length ? <span className="as-chip">No linked cases</span>
      : n ? <span className="as-chip bad">{n} / {linked.length} differ</span>
      : matchOf(id) < linked.length ? <span className="as-chip warn">{linked.length - matchOf(id)} / {linked.length} not executed</span> : <span className="as-pass"><Check size={11} />{linked.length}/{linked.length} passed</span>;
  };
  const title = chosen ? `${chosen.label} ${chosen.title}` : "Verification evidence";

  return (
    <div className="as">
      <aside className="as-nav" aria-label="Rules">
        <h2>Rule &amp; Test Suite Navigator</h2>
        <div className="as-filter">
          <label className="as-search"><Search size={13} /><input aria-label="Filter rules" placeholder="Filter rules..." value={query} onChange={(e) => setQuery(e.target.value)} /></label>
          <button className="as-icon" aria-label="Failed rules first" aria-pressed={failedFirst} title="Failed rules first" onClick={() => setFailedFirst(!failedFirst)}><SlidersHorizontal size={13} /></button>
          <button className="as-icon" aria-label="Show failed only" aria-pressed={group === "failed"} title="Show failed only" onClick={() => setGroup(group === "failed" ? "all" : "failed")}><Filter size={13} /></button>
        </div>
        <div className="as-seg">
          {([["all", "All", rules.length], ["failed", "Failed", failing], ["passed", "Passed", rules.filter(passedRule).length]] as const).map(([id, label, n]) =>
            <button key={id} aria-pressed={group === id} onClick={() => setGroup(id)}>{label} ({n})</button>)}
        </div>
        <ul>
          <li><button aria-current={!chosen} onClick={() => pick(ALL)}><b>All cases</b><span>{results.filter((x) => x.verdict !== "infra_error").length} compared</span></button></li>
          {listed.map((r) => (
            <li key={r.id}><button aria-current={chosen?.id === r.id} onClick={() => pick(r.id)}>
              <b>{r.label}</b>{chosen?.id === r.id && <span className="as-active">Active selection</span>}<span>{r.title}</span><small>{badge(r.id)}</small>
            </button></li>
          ))}
        </ul>
        {v && <div className="as-coverage">
          <h3>Verification Coverage:</h3>
          <div className="as-bar"><i style={{ width: `${pct}%` }} /></div>
          <p>{pct}% passed ({matched} / {results.length} cases) <span>{failing} of {rules.length} rules failing</span></p>
        </div>}
      </aside>

      <div className="as-main">
        <p className="as-crumbs"><button onClick={() => go(`/overview?run=${run.id}`)}>Assurance</button> / <span>Business Rules</span> / <b>{title}</b></p>
        <div className="as-head">
          <div>
            <h1>{title}</h1>
            {chosen && !linked.length && <p className="note">No test case is linked to this rule, so all cases are shown.</p>}
            <p><span className={`as-chip ${bad.length ? "bad" : unrun ? "warn" : cases.length ? "ok" : ""}`}>{bad.length} Mismatches (differ)</span> {cases.length} test cases total{unrun > 0 && `, ${unrun} not executed`}{v && uncovered(run, v).length > 0 && `, ${uncovered(run, v).length} skipped`}
              {v && ` · Last run: ${v.execution_mode === "docker" ? "Docker" : "Mock, nothing was executed"}`}{s.view && !s.view.trust.server_generated && " · not produced by this server"}</p>
          </div>
          <div className="as-actions">
            <button className="as-btn" disabled={!canVerify} title="Runs every test case on both programs" onClick={() => void s.actions.reverify()}><RefreshCw size={13} />{run.status === "running" ? "Running" : "Re-verify Rule"}</button>
            <div className="as-menu">
              <button className="as-btn" aria-expanded={menu} onClick={() => setMenu(!menu)}><Pencil size={13} />Fix &amp; Edit Code<ChevronDown size={13} /></button>
              {menu && <div>
                <button disabled={!proposed || !idle} onClick={() => { setMenu(false); void s.actions.applyRepair(proposed!.id); }}>Apply proposed change</button>
                <button onClick={() => (pyLine ? goto.python(pyLine, "/assurance") : go(`/workspace?run=${run.id}`))}>Edit in code workspace</button>
              </div>}
            </div>
            {cobolLine && <button className="as-btn" onClick={() => goto.cobol(cobolLine, "/assurance")}><ExternalLink size={13} />Open original COBOL L{cobolAt(cobolLine).line}</button>}
            {pyLine && <button className="as-btn" onClick={() => goto.python(pyLine, "/assurance")}><Printer size={13} />Open Python L{pythonAt(pyLine).line}</button>}
          </div>
        </div>
        {stale && <p className="as-stale" role="status"><b>Evidence is stale.</b> {s.view!.stale_reasons.join(" ")}</p>}
        {!v && <p className="as-empty">Nothing has been verified yet.</p>}

        {focus && (
          <section className={`as-card as-diff${stale ? " is-stale" : ""}`}>
            <h2>Discrepancy Analysis — {focus.verdict === "match" ? "No Discrepancy Detected" : focus.verdict === "mismatch" ? "Outputs Differ" : VERDICTS[focus.verdict].label}</h2>
            <div className="as-compare">
              {(["cobol", "python"] as const).map((key, i) => {
                const side = focus[key];
                const formula = chosen ? sourceLines(key === "cobol" ? run.cobol_source : run.python_source ?? "", chosen[key]) : "";
                return (
                  <div key={key} className="as-side" style={{ order: i * 2 }}>
                    <h3>{key === "cobol" ? "COBOL Execution" : "Python Execution (Decimal Translation)"}</h3>
                    {formula && <><h4>Spec / Formula:</h4><pre><code>{formula}</code></pre></>}
                    <h4>Trace (Case {focus.test_case_id}):</h4>
                    <p><code>input {input(focus.test_case_id).trimEnd().replace(/\n/g, " | ") || "(none)"}</code></p>
                    {(side.status !== "ok" || side.exit_code !== 0) && <p className="tone-warn">{side.status}, exit {side.exit_code ?? "none"}</p>}
                    <p><b>Result:</b></p>
                    <pre className="output">{out(side.stdout)}</pre>
                    {side.stderr && <pre className="output tone-bad">{side.stderr}</pre>}
                    {key === "python" && hasFix && <div className="side-body"><h4>Suggested Fix:</h4><Repair /></div>}
                  </div>
                );
              })}
              <div className="as-delta" style={{ order: 1 }}>
                <b data-ok={focus.verdict === "match"}>{focus.verdict === "match" ? "Δ 0" : focus.diffs.length ? `Δ ${focus.diffs.length} diff${focus.diffs.length === 1 ? "" : "s"}` : VERDICTS[focus.verdict].label}</b>
                <p>{focus.verdict === "match" ? "Outputs match" : focus.diffs.map((d) => `${d.channel}${d.line ? ` line ${d.line}` : ""}`).join(", ") || (behaved(focus) ? "Outputs do not match" : "Nothing was compared")}</p>
              </div>
            </div>
          </section>
        )}

        {chosen && (
          <div className="as-sources">
            <section className="as-card">
              <header><b>COBOL Source</b> · {(cobolLine ? cobolAt(cobolLine).path : run.module_path ?? "program").split("/").pop()} {span(chosen.cobol, cobolAt)}{cobolLine && <button className="as-link" aria-label="Open COBOL source" onClick={() => goto.cobol(cobolLine, "/assurance")}><ExternalLink size={13} /></button>}</header>
              {chosen.cobol.length ? code(chosen.cobol, run.cobol_source, cobolAt, (n) => goto.cobol(n, "/assurance"), <><Info size={11} />COBOL behavior</>) : <p className="as-empty">No mapped lines.</p>}
            </section>
            <section className="as-card">
              <header><b>Python Translated</b> · candidate v{run.candidate_version ?? 1} {span(chosen.python, pythonAt)}{pyLine && <button className="as-link" aria-label="Open Python source" onClick={() => goto.python(pyLine, "/assurance")}><ExternalLink size={13} /></button>}</header>
              {chosen.python.length ? code(chosen.python, run.python_source ?? "", pythonAt, (n) => goto.python(n, "/assurance"), <><AlertTriangle size={11} />Check against COBOL</>) : <p className="as-empty">No marker for this rule.</p>}
            </section>
          </div>
        )}

        <section className="as-card">
          <button className="as-mutation" aria-expanded={open} onClick={() => setOpen(!open)}>
            <Activity size={14} /><b>Mutation Testing:</b>
            {m ? <>
              <span>{`${c?.planned ?? m.total} mutants generated · ${m.killed} killed${m.score !== null ? ` (${percent(m.score)})` : ""} · ${m.survived} survived${!c ? " · completeness not recorded" : !c.complete ? " · PARTIAL analysis" : ""}`}</span>
              <span className="as-bar short"><i style={{ width: `${(m.score ?? 0) * 100}%` }} /></span>
              <span>{gaps[0] ? <>Surviving mutant: <code>{gaps[0].mutant.description}</code></> : "No survivors"}</span>
            </> : <span>No mutation report.</span>}
            <ChevronRight className="as-chevron" size={14} />
          </button>
          {open && <div className="as-mutants">
            {c && <p>Planned {c.planned}, evaluated {c.evaluated}, timeout {c.timeout}, invalid {c.invalid}, inconclusive {c.inconclusive}, untested {c.untested}, not rescored {c.not_rescored}; score over {c.score_denominator}.</p>}
            {m?.mutants.map((x) => <p key={x.id}><b>{x.id}</b><button className="link" onClick={() => goto.python(x.line, "/assurance")}>{x.description}</button><span className={`as-chip ${x.status === "killed" ? "ok" : "warn"}`}>{x.status}</span>{gaps.find((g) => g.mutant.id === x.id)?.reason && <span>{gaps.find((g) => g.mutant.id === x.id)!.reason}</span>}</p>)}
            <p>A surviving mutant is a gap in the tests, not a confirmed defect.</p>
            <div className="as-actions">
              <button className="as-btn" disabled={!canVerify} title="Mutation testing runs as part of verification" onClick={() => void s.actions.reverify()}>Run mutation testing</button>
              <button className="as-btn" disabled={!idle || !m} onClick={() => void s.actions.proposeTests()}>Generate targeted tests</button>
            </div>
            {v && <div className="side-body"><Proposals /><AddCase /></div>}
          </div>}
        </section>

        <h2 className="as-h2">Differential Evidence &amp; Test Cases Explorer</h2>
        <div className="as-tools">
          <div className="as-seg">
            {([["differs", "Differs", bad.length], ["match", "Match", good], ["all", "All", cases.length]] as const).map(([id, label, n]) =>
              <button key={id} data-tone={id} aria-pressed={shownTab === id} onClick={() => setTab(id)}>{label} ({n})</button>)}
          </div>
          <label className="as-search"><Search size={13} /><input aria-label="Search cases" placeholder="Search cases..." value={search} onChange={(e) => setSearch(e.target.value)} /></label>
        </div>
        <div className={`as-table${stale ? " is-stale" : ""}`}>
          <table>
            <thead><tr><th>Case ID &amp; Tag</th><th>Inputs</th><th>COBOL Output</th><th>Python Output</th><th>Status</th><th /></tr></thead>
            <tbody>{rows.map((x) => (
              <tr key={x.test_case_id}>
                <td>{x.test_case_id} · {x.origin}</td>
                <td>{input(x.test_case_id).trimEnd().split("\n").map((l, i) => <span key={i} className="as-chip">{l}</span>)}</td>
                <td><b><code>{out(x.cobol.stdout)}</code></b></td>
                <td>{x.verdict !== "mismatch" ? <code>{out(x.python.stdout)}</code> : <><code className="as-red">{out(x.python.stdout)}</code> <span className="as-chip bad">mismatch</span></>}</td>
                <td><span className={`as-chip ${VERDICTS[x.verdict].tone}`}>{VERDICTS[x.verdict].label}</span></td>
                <td className="as-rowactions">
                  <button className="as-btn" onClick={inspect}>Inspect Diff</button>
                  <button className="as-btn" onClick={() => setPicked(x.test_case_id)}>Trace Execution</button>
                </td>
              </tr>
            ))}</tbody>
          </table>
          {!rows.length && <p className="as-empty">No cases here.</p>}
        </div>
      </div>
    </div>
  );
}
