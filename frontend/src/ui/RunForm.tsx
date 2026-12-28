import { useEffect, useRef, useState, type FormEvent } from "react";
import type { TestCase } from "../api/types";
import { api, type NewRun } from "../api/client";
import { EXAMPLE } from "../lib/example";
import { errorText, SETUP } from "../lib/runState";
import { go } from "../nav";
import { readText } from "./ImportForm";

export type RunMode = "modernize" | "existing";

/** JSON (a list of test cases), or plain stdin texts separated by a line holding only `---`. */
export function parseCases(text: string): TestCase[] {
  const t = text.trim();
  if (!t) return [];
  if (t.startsWith("[")) {
    const cases = JSON.parse(t) as TestCase[];
    if (!Array.isArray(cases)) throw new Error("expected a list of test cases");
    return cases;
  }
  return t.split(/^---[ \t]*$/m).map((part, i) => ({ id: `T${i + 1}`, stdin: part.replace(/^\n/, "").replace(/\n*$/, "\n"), origin: "manual" as const }));
}

/** Starts a modernization, or a verification of Python the user already has: from a project entry point,
 *  or from one COBOL program. `only` hides the mode choice when the screen around it already made it. */
export function RunForm({ project, initial = "modernize", only }: { project?: { id: number; snapshot: number; module: string }; initial?: RunMode; only?: RunMode }) {
  const [chosen, setMode] = useState<RunMode>(initial);
  const mode = only ?? chosen;
  const existing = mode === "existing";
  const [name, setName] = useState("");
  const [cobol, setCobol] = useState("");
  const [cases, setCases] = useState("");
  const [python, setPython] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const lock = useRef(false);
  // without a translator a run with no Python would be stored and never processed
  const [translator, setTranslator] = useState(true);
  useEffect(() => { api.health().then((h) => setTranslator(h.translation?.available !== false)).catch(() => {}); }, []);
  const noTranslator = !translator && !existing;
  const load = async (file: File | undefined, into: (text: string) => void) => {
    if (!file) return;
    try { into(await readText(file)); setError(null); } catch (err) { setError(err instanceof Error ? err.message : String(err)); }
  };
  const upload = (label: string, accept: string, into: (text: string) => void) => (
    <label className="upload-file">{label}<input type="file" accept={accept} onChange={(e) => { void load(e.target.files?.[0], into); e.target.value = ""; }} /></label>
  );

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (lock.current) return;
    let tests: TestCase[];
    try { tests = parseCases(cases); } catch (err) { setError(`Test cases: ${err instanceof Error ? err.message : err}`); return; }
    if (!tests.length) { setError("Add at least one test case: without one, nothing can be verified."); return; }
    if (existing && !python.trim()) { setError("Add the Python you want verified."); return; }
    lock.current = true;
    setSending(true);
    setError(null);
    const body: NewRun = {
      name: name.trim() || project?.module || "COBOL program", test_cases: tests, submitted_from: "studio",
      ...(existing ? { python_source: python } : {}),
      ...(project ? { project_id: project.id, snapshot_id: project.snapshot, module_path: project.module } : { cobol_source: cobol }),
    };
    try { go(`/workspace?run=${(await api.createRun(body)).id}`); }
    catch (err) { setError(errorText(err)); lock.current = false; setSending(false); }
  };

  return (
    <form className="live-form" onSubmit={submit} aria-label="Start modernization">
      {!only && <div className="wf-modes" role="group" aria-label="Mode">
        <button type="button" aria-pressed={!existing} onClick={() => setMode("modernize")}>Modernize and verify</button>
        <button type="button" aria-pressed={existing} onClick={() => setMode("existing")}>Verify existing Python</button>
      </div>}
      <p className="note">{existing ? "No AI translation: your Python is compared with the COBOL and labelled as externally supplied." : "Gemini translates the COBOL to Python, which is then compared with the COBOL."}</p>
      <label>Run name<input value={name} onChange={(e) => setName(e.target.value)} placeholder={project?.module ?? "Loan processing"} /></label>
      {!project && <><label>COBOL source<textarea value={cobol} onChange={(e) => setCobol(e.target.value)} required spellCheck={false} /></label>
        {upload("Load COBOL from a file", ".cbl,.cob,.cobol", setCobol)}</>}
      <label>Test cases (required): JSON list, or stdin texts separated by ---
        <textarea value={cases} onChange={(e) => setCases(e.target.value)} spellCheck={false} />
      </label>
      {upload("Load test cases from a file", ".json,.txt", setCases)}
      {existing && <><label>Python candidate (required)
        <textarea value={python} onChange={(e) => setPython(e.target.value)} spellCheck={false} />
      </label>
      {upload("Load Python from a file", ".py", setPython)}
      {translator ? null : <p className="note">No translator is configured, so the run is created first; start verification from the run.</p>}</>}
      {noTranslator && <p className="note tone-bad" role="alert">The backend has no translator, so it cannot modernize: {SETUP}. You can still verify existing Python.</p>}
      {error && <p className="note tone-bad" role="alert">{error}</p>}
      <div className="row">
        <button className="btn" type="submit" disabled={sending || noTranslator || (!project && !cobol.trim())}>{sending ? "Starting…" : existing ? "Create verification run" : "Start modernization"}</button>
        {!project && <button className="btn ghost" type="button" onClick={() => { setName(EXAMPLE.name); setCobol(EXAMPLE.cobol); setCases(JSON.stringify(EXAMPLE.cases, null, 2)); }}>Fill in the loan example</button>}
      </div>
    </form>
  );
}
