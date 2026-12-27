/* Everything the screens know comes from the backend. This holds the open run, the reviewer's unsaved
   draft and view preferences; no result is computed or kept here. */
import { reported } from "../lib/live";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "../api/client";
import type { EvidenceView, Health, RepairProposal, Review, ReviewDecision, Run, TestCase, TestProposal, VersionList } from "../api/types";
import { modulesOf, withModule } from "../lib/bundle";
import { errorText, isActive } from "../lib/runState";
import { approval } from "../lib/view";

export const POLL_MS = 1500;
export type Mode = "single" | "compare" | "diff";
export type SideTab = "actions" | "evidence" | "findings" | "review";
export type BottomTab = "activity" | "problems" | "tests" | "output";

export interface FileEntry { key: string; path: string; group: "original" | "modern" | "tests" | "evidence"; lang: string; text: string; role?: string }

interface Ui {
  active: string; tabs: string[]; mode: Mode; rule: string | null; focus: { key: string; line: number; n: number } | null;
  side: SideTab; bottom: BottomTab; leftOpen: boolean; rightOpen: boolean; bottomOpen: boolean; fontSize: number; wrap: boolean;
  selectedCase: string | null;
}

interface Session {
  id: number; run: Run; view: EvidenceView | null; reviews: Review[]; decision: ReviewDecision | null;
  versions: VersionList | null; originals: Record<string, string>; repairs: RepairProposal[];
}

const UI: Ui = {
  active: "", tabs: [], mode: "compare", rule: null, focus: null, side: "actions", bottom: "activity",
  leftOpen: true, rightOpen: true, bottomOpen: true, fontSize: 12, wrap: false, selectedCase: null,
};

async function loadSession(id: number): Promise<Session> {
  const run = await api.getRun(id);
  const [view, reviews, exported, versions, repairs] = await Promise.all([
    api.evidence(id), api.listReviews(id), api.exportRun(id), api.versions(id).catch(() => null), api.repairs(id).catch(() => []),
  ]);
  const originals: Record<string, string> = {};
  const cobol = (run.source_files ?? []).filter((f) => f.language === "cobol");
  if (run.project_id != null && run.snapshot_id != null) {
    await Promise.all(cobol.map(async (f) => {
      try { originals[f.path] = (await api.fileContent(run.project_id!, f.path, run.snapshot_id!)).content; }
      catch { originals[f.path] = "* This file could not be loaded from the project snapshot.\n"; }
    }));
  } else originals[cobol[0]?.path ?? "program.cbl"] = run.cobol_source;
  return { id, run, view, reviews, decision: exported.latest_human_decision, versions, originals, repairs };
}

export function filesOf(run: Run, originals: Record<string, string>, python: string): FileEntry[] {
  const roles = Object.fromEntries((run.source_files ?? []).map((f) => [f.path, f.role]));
  const json = (v: unknown) => JSON.stringify(v, null, 2) + "\n";
  const file = (group: FileEntry["group"], path: string, lang: string, text: string): FileEntry =>
    ({ key: `${group}/${path}`, group, path, lang, text, role: roles[path] });
  return [
    ...Object.entries(originals).map(([path, text]) => file("original", path, "cobol", text)),
    ...(python || run.python_source !== null ? modulesOf(python).map((m) => file("modern", m.path, "python", m.text)) : []),
    ...(run.test_cases?.length ? [file("tests", "cases.json", "json", json(run.test_cases))] : []),
    ...(run.business_rules ? [file("evidence", "business_rules.json", "json", json(run.business_rules))] : []),
    ...(run.verification ? [file("evidence", "verification.json", "json", json(run.verification))] : []),
    ...(run.mutation ? [file("evidence", "mutation.json", "json", json(run.mutation))] : []),
  ];
}

function useStoreValue(runId: number | null) {
  const [ui, setUi] = useState<Ui>(UI);
  const [session, setSession] = useState<Session | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ tone: "ok" | "bad" | "warn"; text: string } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [draft, setDraft] = useState<{ runId: number; base: string; baseSha: string | null; text: string } | null>(null);
  const [health, setHealth] = useState<Health | null>(null);
  const [offline, setOffline] = useState(false);
  const [reviewer, setReviewerState] = useState(() => localStorage.getItem("vs.reviewer") ?? "");
  const [activity, setActivity] = useState<{ at: string; text: string }[]>([]);
  const [proposals, setProposals] = useState<{ runId: number; current: boolean; list: TestProposal[] } | null>(null);
  const current = useRef(runId);
  current.current = runId;
  const lock = useRef(false);
  const seq = useRef(0);

  const set = useCallback((patch: Partial<Ui> | ((p: Ui) => Partial<Ui>)) => {
    setUi((p) => ({ ...p, ...(typeof patch === "function" ? patch(p) : patch) }));
  }, []);
  const log = useCallback((text: string) => {
    setActivity((a) => (a[a.length - 1]?.text === text ? a : [...a, { at: new Date().toLocaleTimeString(), text }].slice(-200)));
  }, []);

  useEffect(() => {
    const check = () => api.health().then((h) => { setHealth(h); setOffline(false); }).catch(() => setOffline(true));
    check();
    const t = setInterval(check, 10000);
    return () => clearInterval(t);
  }, []);

  const reload = useCallback(async () => {
    const id = current.current;
    if (id === null) return;
    const n = ++seq.current;
    try {
      const next = await loadSession(id);
      if (n !== seq.current || current.current !== id) return; // a newer request or another run won
      setSession(next);
      setError(null);
    } catch (e) {
      if (n === seq.current && current.current === id) setError(errorText(e));
    }
  }, []);

  useEffect(() => {
    setSession(null); setError(null); setNotice(null); setProposals(null); setActivity([]);
    setUi((p) => ({ ...p, active: "", tabs: [], rule: null, focus: null, selectedCase: null }));
    void reload();
  }, [runId, reload]);

  const run = session && session.id === runId ? session.run : null;
  const told = useRef(new Set<string>()), last = useRef<string | undefined>(undefined);
  useEffect(() => { if (run && !isActive(run)) told.current.clear(); }, [run]);
  const active = !!run && isActive(run);
  const repairing = !!session?.repairs.some((r) => r.status === "generating");

  // the "queued" banner is no longer true once the run has finished
  useEffect(() => {
    if (run?.status === "completed" || run?.status === "failed") setNotice((n) => (n?.text === "Verification queued." ? null : n));
  }, [run?.status]);

  useEffect(() => {
    const results = reported(run?.progress?.message);
    if (results.length) {
      for (const [id, verdict] of results) {
        const line = `${run!.id}/${run!.progress!.stage}/${id}`;
        if (!told.current.has(line)) { told.current.add(line); log(`${run!.progress!.stage}: ${id} ${verdict}`); }
      }
    } else if (run?.progress?.message) log(`${run.progress.stage}: ${run.progress.message}`);
    else if (run) log(`status: ${run.status}`);
  }, [run?.status, run?.progress?.stage, run?.progress?.message, log]);

  useEffect(() => {
    if (runId === null || (!active && !repairing)) return;
    let waiting = false;
    const t = setInterval(async () => {
      if (waiting) return;
      waiting = true;
      try {
        const p = await api.progress(runId);
        // a new stage may have stored results (the finished comparison), so read the run again
        const moved = p.progress?.stage !== last.current;
        last.current = p.progress?.stage;
        if (!isActive(p) || repairing || moved) await reload();
        else setSession((s) => (s && s.id === runId ? { ...s, run: { ...s.run, status: p.status, progress: p.progress } } : s));
      } catch (e) { log(errorText(e)); }
      finally { waiting = false; }
    }, POLL_MS);
    return () => clearInterval(t);
  }, [active, repairing, runId, reload, log]);

  const mine = draft && draft.runId === runId ? draft : null;
  const python = mine?.text ?? run?.python_source ?? "";
  const unsaved = !!mine && mine.text !== (run?.python_source ?? "");
  const files = useMemo(() => (run && session ? filesOf(run, session.originals, python) : []), [run, session, python]);

  const editModule = useCallback((path: string, text: string) => {
    if (!run) return;
    setDraft((d) => {
      const keep = d && d.runId === run.id && d.text !== (run.python_source ?? "") ? d
        : { runId: run.id, base: run.python_source ?? "", baseSha: session?.view?.candidate_sha256 ?? null, text: run.python_source ?? "" };
      return { ...keep, text: withModule(keep.text, path, text) };
    });
  }, [run, session]);

  /** One change at a time; the screen is reloaded afterwards, whether it was accepted or refused. */
  const act = useCallback(async (label: string, fn: () => Promise<string | void>) => {
    if (lock.current) return false;
    lock.current = true;
    setBusy(label);
    setNotice(null);
    let ok = false;
    try {
      const done = await fn();
      ok = true;
      if (done) { setNotice({ tone: "ok", text: done }); log(done); }
    } catch (e) {
      const text = `${label} failed: ${errorText(e)}`;
      setNotice({ tone: "bad", text });
      log(text);
    } finally {
      await reload();
      lock.current = false;
      setBusy(null);
    }
    return ok;
  }, [reload, log]);

  const openFile = useCallback((key: string, line?: number) => {
    set((p) => ({
      tabs: p.tabs.includes(key) ? p.tabs : [...p.tabs, key], active: key,
      mode: p.mode === "diff" ? "single" : p.mode,
      focus: line ? { key, line, n: (p.focus?.n ?? 0) + 1 } : p.focus,
    }));
  }, [set]);
  const closeTab = useCallback((key: string) => set((p) => {
    const tabs = p.tabs.filter((t) => t !== key);
    return { tabs, active: p.active === key ? tabs[tabs.length - 1] ?? "" : p.active };
  }), [set]);

  const setReviewer = useCallback((name: string) => { localStorage.setItem("vs.reviewer", name); setReviewerState(name); }, []);
  const view = run ? session!.view : null;
  const sha = view?.candidate_sha256 ?? null;
  const name = reviewer.trim();

  const actions = {
    save: () => act("Save", async () => {
      if (!run || !mine) return;
      const r = await api.editCandidate(run.id, { python_source: mine.text, editor: name || "web", expected_candidate_sha256: mine.baseSha });
      setDraft(null);
      return r.reverification === "queued" ? "Candidate saved. Verification is queued."
        : r.reverification === "no_tests" ? "Candidate saved. Add test cases and run verification."
        : "Candidate saved. No translation pipeline is configured; use Run Verification to check it.";
    }),
    discard: () => setDraft(null),
    /** `tests`, when given, replaces the suite and verifies it in one step, without a model. */
    reverify: (tests?: TestCase[]) => act("Verification", async () => {
      if (!run || !sha) return;
      await api.reverify(run.id, sha, tests);
      return "Verification queued.";
    }),
    translate: () => act("Translation request", async () => {
      if (!run) return;
      await api.translate(run.id);
      return "Translation queued. Nothing is executed until you run verification.";
    }),
    cancel: () => act("Cancel", async () => {
      if (!run) return;
      const r = await api.cancel(run.id, name || "web");
      return r.state === "cancelled" ? "Cancelled." : "Cancellation requested. Work already in flight finishes first.";
    }),
    /** `shown` is what was on screen when the button was rendered: it is never fetched again here. */
    decide: (decision: ReviewDecision, comment: string, shown: ReturnType<typeof approval>["ready"]) => act("Review", async () => {
      if (!run) return;
      if (decision === "approve" && !shown) throw new Error("this run cannot be approved");
      await api.addReview(run.id, decision === "approve" ? { reviewer: name, decision, comment, ...shown! }
        : { reviewer: name, decision, comment, expected_candidate_sha256: sha });
      return decision === "approve" ? "Approval recorded." : decision === "reject" ? "Rejection recorded." : "Change request recorded.";
    }),
    restore: (version: number) => act("Restore", async () => {
      if (!run || !sha) return;
      await api.restoreVersion(run.id, version, { editor: name || "web", expected_candidate_sha256: sha });
      setDraft(null);
      return `Version ${version} restored.`;
    }),
    proposeRepair: () => act("Repair proposal", async () => {
      if (!run || !sha) return;
      await api.proposeRepair(run.id, sha);
      return "Repair requested.";
    }),
    applyRepair: (id: number) => act("Apply repair", async () => {
      if (!run || !sha) return;
      await api.applyRepair(run.id, id, { editor: name || "web", expected_candidate_sha256: sha });
      return "Repair applied as a new version.";
    }),
    rejectRepair: (id: number) => act("Reject repair", async () => {
      if (!run) return;
      await api.rejectRepair(run.id, id, name || "web");
      return "Repair rejected.";
    }),
    proposeTests: () => act("Test proposals", async () => {
      if (!run) return;
      const r = await api.testProposals(run.id);
      setProposals({ runId: run.id, current: r.evidence_current, list: r.proposals });
      return r.proposals.length ? `${r.proposals.length} test proposals.` : "No test could be proposed for the current evidence.";
    }),
    addCase: (item: TestCase) => act("Add test case", async () => {
      if (!run) return;
      if (!sha) return;
      await api.reverify(run.id, sha, [...(run.test_cases ?? []), item]);
      return `Test case ${item.id} added.`;
    }),
  };

  return {
    ...ui, set, runId, run, view, session: run ? session : null, error, notice, setNotice, busy, python, unsaved,
    draftStale: !!mine && mine.base !== (run?.python_source ?? ""),
    files, editModule, openFile, closeTab, reload, actions, health, offline, reviewer, setReviewer, activity,
    proposals: proposals && proposals.runId === runId ? proposals : null, running: active,
  };
}

export type Store = ReturnType<typeof useStoreValue>;
const Ctx = createContext<Store | null>(null);

export function StoreProvider({ runId, children }: { runId: number | null; children: ReactNode }) {
  return <Ctx.Provider value={useStoreValue(runId)}>{children}</Ctx.Provider>;
}

export function useStore() {
  const v = useContext(Ctx);
  if (!v) throw new Error("useStore outside StoreProvider");
  return v;
}
