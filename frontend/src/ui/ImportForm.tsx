import { useEffect, useRef, useState, type FormEvent } from "react";
import { Cable, FileUp, GitBranch } from "lucide-react";
import { api } from "../api/client";
import type { MainframeStatus } from "../api/types";
import { errorText } from "../lib/runState";
import AIFileTree from "../components/kokonutui/ai-file-tree";

type Source = "upload" | "git" | "mainframe";
export interface Picked { path: string; file: File }

const SOURCE_FILE = /\.(cbl|cob|cobol|cpy|copy)$/i; // the suffixes the backend accepts

/** Reads a file as UTF-8, refusing to replace bytes it cannot decode. */
export async function readText(file: File): Promise<string> {
  const bytes = await file.arrayBuffer();
  try { return new TextDecoder("utf-8", { fatal: true }).decode(bytes); }
  catch { throw new Error(`${file.name} is not UTF-8 text`); }
}

/** Splits a selection into what will be imported and what will not, keeping the folders below the chosen one. */
export function sortPicked(files: Picked[]) {
  const shown = files.filter((f) => !/(^|\/)\.[^/]*\//.test(f.path)); // inside .git and the like: only counted
  return { accepted: shown.filter((f) => SOURCE_FILE.test(f.path)), ignored: shown.filter((f) => !SOURCE_FILE.test(f.path)).map((f) => f.path), hidden: files.length - shown.length };
}

const fromInput = (list: FileList | null) => Array.from(list ?? []).map((file) => ({
  file, path: file.webkitRelativePath ? file.webkitRelativePath.split("/").slice(1).join("/") : file.name,
}));

/** A dropped folder is not in `dataTransfer.files`: it has to be walked. */
async function fromDrop(data: DataTransfer): Promise<{ root: string; files: Picked[] }> {
  const entries = Array.from(data.items ?? []).map((i) => i.webkitGetAsEntry?.()).filter((e): e is FileSystemEntry => !!e);
  if (!entries.length) return { root: "", files: fromInput(data.files) };
  const files: Picked[] = [];
  const walk = async (entry: FileSystemEntry, prefix: string): Promise<void> => {
    if (entry.isFile) {
      files.push({ path: prefix + entry.name, file: await new Promise<File>((ok, no) => (entry as FileSystemFileEntry).file(ok, no)) });
      return;
    }
    const reader = (entry as FileSystemDirectoryEntry).createReader();
    for (;;) { // a directory is returned in batches
      const batch = await new Promise<FileSystemEntry[]>((ok, no) => reader.readEntries(ok, no));
      if (!batch.length) return;
      for (const child of batch) await walk(child, `${prefix}${entry.name}/`);
    }
  };
  const single = entries.length === 1 && entries[0].isDirectory;
  for (const e of entries) await walk(e, "");
  return { root: single ? entries[0].name : "", files: single ? files.map((f) => ({ ...f, path: f.path.slice(entries[0].name.length + 1) })) : files };
}

/** Creates a project (when `projectId` is absent) and imports source into it. */
export function ImportForm({ projectId, onDone, onCancel }: { projectId?: number; onDone: (id: number) => void; onCancel?: () => void }) {
  const [source, setSource] = useState<Source>("upload");
  const [name, setName] = useState("");
  const [files, setFiles] = useState<Picked[]>([]);
  const [ignored, setIgnored] = useState<string[]>([]);
  const [hidden, setHidden] = useState(0);
  const [over, setOver] = useState(false);
  const [repo, setRepo] = useState("");
  const [ref, setRef] = useState("");
  const [sub, setSub] = useState("");
  const [dataset, setDataset] = useState("");
  const [mainframe, setMainframe] = useState<MainframeStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const made = useRef<number | null>(null); // a failed import is retried into the same project
  const lock = useRef(false);
  const chooser = useRef<HTMLInputElement>(null);
  const folder = useRef<HTMLInputElement>(null);
  const creating = projectId === undefined;
  // the picked files join the tree one at a time, as in the design; all of them are imported whatever is shown
  const [shown, setShown] = useState(0);
  const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  const visible = still ? files.length : Math.min(shown + 1, files.length);
  useEffect(() => {
    if (still || shown >= files.length) return;
    const t = window.setTimeout(() => setShown((n) => n + 1), Math.min(260, 2600 / files.length));
    return () => clearTimeout(t);
  }, [shown, files.length, still]);

  useEffect(() => { if (source === "mainframe" && !mainframe) api.mainframeStatus().then(setMainframe).catch((e) => setError(errorText(e))); }, [source, mainframe]);

  const suggest = (value: string) => { if (value) setName((n) => n || value); };
  const take = (picked: { file: File; path: string }[], root: string) => {
    const sorted = sortPicked(picked);
    setShown((n) => Math.min(n, files.length)); // what is already listed does not animate again
    // a later choice adds to the list; choosing the same path again replaces that file
    setFiles((old) => [...old.filter((f) => !sorted.accepted.some((n) => n.path === f.path)), ...sorted.accepted]);
    setIgnored(sorted.ignored);
    setHidden(sorted.hidden);
    setError(null);
    suggest(root);
  };

  const why = creating && !name.trim() ? "Enter a project name."
    : source === "upload" ? (files.length ? null : ignored.length ? "None of the chosen files is a .cbl, .cob or .cpy file." : "Choose at least one .cbl, .cob or .cpy file.")
    : source === "git" ? (repo.trim() ? null : "Enter the repository URL.")
    : !mainframe?.configured ? "Mainframe access is not configured." : dataset.trim() ? null : "Enter the source dataset.";

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (lock.current || why) return;
    lock.current = true;
    setSending(true);
    setError(null);
    try {
      const contents = source === "upload" ? await Promise.all(files.map(async (f) => ({ path: f.path, content: await readText(f.file) }))) : [];
      const id = projectId ?? made.current ?? (await api.createProject(name.trim())).id;
      made.current = id;
      if (source === "upload") await api.importFiles(id, contents);
      else if (source === "git") await api.importGit(id, { repository_url: repo.trim(), ...(ref.trim() ? { ref: ref.trim() } : {}), ...(sub.trim() ? { subdirectory: sub.trim() } : {}) });
      else await api.importMainframe(id, dataset.trim());
      onDone(id);
    } catch (err) {
      const message = err instanceof TypeError ? errorText(err) : err instanceof Error ? err.message : String(err);
      setError(creating && made.current !== null ? `The project was created, but nothing was imported: ${message}. Correct the source and try again.` : message);
    }
    lock.current = false;
    setSending(false);
  };

  const option = (id: Source, label: string, detail: string, Icon: typeof FileUp) => (
    <button type="button" className="source" aria-pressed={source === id} onClick={() => { setSource(id); setError(null); }}><Icon size={17} /><b>{label}</b><small>{detail}</small></button>
  );

  return (
    <form className="new-project" onSubmit={submit} aria-label="Import source">
      <h2>{creating ? "New project" : "Import more source"}</h2>
      {creating && <label className="field">Project name (required)<input value={name} onChange={(e) => setName(e.target.value)} maxLength={200} /></label>}
      <div className="sources">
        {option("upload", "Upload files", "COBOL and copybooks", FileUp)}
        {option("git", "Import from Git", "A GitHub repository", GitBranch)}
        {option("mainframe", "Mainframe", "Through z/OSMF", Cable)}
      </div>
      {source === "upload" && <>
        <button type="button" className="drop" data-over={over} data-testid="drop" onClick={() => chooser.current?.click()}
          onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
          onDrop={(e) => { e.preventDefault(); setOver(false); void fromDrop(e.dataTransfer).then((d) => take(d.files, d.root)).catch(() => setError("The dropped items could not be read.")); }}>
          Drop .cbl, .cob or .cpy files or a folder here, or choose files
        </button>
        <button type="button" className="btn ghost" style={{ alignSelf: "flex-start" }} onClick={() => folder.current?.click()}>Choose a folder</button>
        <input ref={chooser} type="file" multiple hidden aria-label="Files" accept=".cbl,.cob,.cobol,.cpy,.copy" onChange={(e) => { take(fromInput(e.target.files), ""); e.target.value = ""; }} />
        <input ref={folder} type="file" multiple hidden aria-label="Folder" {...{ webkitdirectory: "" }} onChange={(e) => {
          take(fromInput(e.target.files), e.target.files?.[0]?.webkitRelativePath.split("/")[0] ?? ""); e.target.value = "";
        }} />
        {files.length > 0 && <>
          <AIFileTree plain title="Project files" className="max-w-none" role="group" aria-label="Files to import"
            files={files.slice(0, visible).map((f, i) => ({ path: f.path, status: "added" as const, additions: 0, deletions: 0, writing: !still && i === shown && shown < files.length }))}
            onRemove={(path) => setFiles((all) => all.filter((f) => f.path !== path))} />
        </>}
        {ignored.length > 0 && <>
          <p className="note">{ignored.length} ignored (not COBOL or copybook files)</p>
          <ul className="picked" aria-label="Ignored files">{ignored.map((p) => <li key={p}>{p}<small>ignored</small></li>)}</ul>
        </>}
        {hidden > 0 && <p className="note">{hidden} files in hidden folders such as .git were also left out.</p>}
      </>}
      {source === "git" && <>
        <label className="field">Repository URL (required)<input value={repo} placeholder="https://github.com/team/legacy-loans"
          onChange={(e) => setRepo(e.target.value)} onBlur={() => suggest(repo.trim().replace(/\/+$/, "").replace(/\.git$/i, "").split("/").pop() ?? "")} /></label>
        <label className="field">Branch, tag or commit (optional)<input value={ref} onChange={(e) => setRef(e.target.value)} /></label>
        <label className="field">Subfolder (optional)<input value={sub} onChange={(e) => setSub(e.target.value)} /></label>
      </>}
      {source === "mainframe" && (mainframe?.configured
        ? <>
          <p className="note">Connected host: {mainframe.host}. Allowed: {mainframe.allowed_datasets.join(", ")}</p>
          <label className="field">Source dataset<input value={dataset} onChange={(e) => setDataset(e.target.value)} placeholder="TEAM.LOANS.COBOL" /></label>
        </>
        : <p className="note">{mainframe ? mainframe.problem ?? "Mainframe access is not configured on this backend." : "Checking mainframe configuration…"}</p>)}
      {error && <p className="note tone-bad" role="alert">{error}</p>}
      {why && <p className="note tone-warn" id="create-why">{why}</p>}
      <div className="row">
        <button className="btn" type="submit" disabled={!!why || sending} aria-describedby={why ? "create-why" : undefined}>{sending ? "Importing…" : creating ? "Create project" : "Import"}</button>
        {onCancel && <button className="btn ghost" type="button" onClick={onCancel}>Cancel</button>}
      </div>
    </form>
  );
}
