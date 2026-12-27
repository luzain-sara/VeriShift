import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { ExtractedRule, RunRule, SourceRef } from "../api/types";
import { useStore } from "../state/store";
import { errorText } from "../lib/runState";
import { go } from "../nav";

const text = (v: unknown) => (typeof v === "string" ? v : v == null ? "" : JSON.stringify(v));

/** Rules recorded with the run, and rules the server read from the COBOL. The two are never merged. */
export function RuleEvidence() {
  const s = useStore();
  const run = s.run!;
  const [data, setData] = useState<{ recorded: RunRule[]; extracted: ExtractedRule[]; limitations: string[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    Promise.all([api.runRules(run.id), api.extractedRules(run.id)])
      .then(([a, b]) => { if (live) { setData({ recorded: a.rules, extracted: b.rules, limitations: b.limitations }); setError(null); } })
      .catch((e) => { if (live) setError(errorText(e)); });
    return () => { live = false; };
  }, [run.id, s.view?.candidate_sha256, run.status]);

  const refs = (list: SourceRef[]) => list.map((r, i) => (
    <button key={i} className="link" onClick={() => {
      const file = s.files.find((f) => f.key === `original/${r.path}`) ?? s.files.find((f) => f.group === "original");
      if (file) s.openFile(file.key, r.start_line);
      go(`/workspace?run=${run.id}`);
    }}>{r.path}:{r.start_line}{r.end_line !== r.start_line && `–${r.end_line}`}</button>
  ));

  if (error) return <p className="note tone-warn">Source-linked rules could not be loaded: {error}</p>;
  if (!data) return <p className="note">Loading rules…</p>;
  return (
    <div>
      <h3>Rules recorded with this run</h3>
      {!data.recorded.length && <p className="note">None recorded. A supplied candidate has no model-written rules.</p>}
      <ul className="plain">{data.recorded.map((r, i) => (
        <li key={r.rule_id ?? i}><b>{r.rule_id ?? "rule"}</b> {text(r.description) || text(r.expected_behavior)} <small>{r.extraction}; verification: {r.verification_status}</small> {refs(r.source_refs)}</li>
      ))}</ul>
      <h3>Read from the COBOL source</h3>
      <p className="note">Extracted from the source text. Not a verification result.</p>
      {!data.extracted.length && <p className="note">No rules could be extracted.</p>}
      <ul className="plain">{data.extracted.map((r) => (
        <li key={r.id}><b>{r.id}</b> {r.condition_text ?? r.kind} <small>{r.extraction}{r.proven ? "" : ", not proven"}; {r.semantics}</small> {refs(r.source_refs)}</li>
      ))}</ul>
      {data.limitations.length > 0 && <ul className="plain">{data.limitations.map((l) => <li key={l} className="tone-warn">{l}</li>)}</ul>}
    </div>
  );
}
