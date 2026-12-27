import { useState } from "react";
import { ChevronRight, Lock, Search } from "lucide-react";
import { useStore, type FileEntry } from "../state/store";

export type TreeFile = Pick<FileEntry, "key" | "path" | "group" | "text" | "role">;

const GROUPS: { id: FileEntry["group"]; label: string; hint?: string }[] = [
  { id: "original", label: "Original COBOL", hint: "read only" },
  { id: "modern", label: "Modernized Python", hint: "candidate" },
  { id: "tests", label: "Tests" },
  { id: "evidence", label: "Evidence" },
];
const dirOf = (path: string) => path.split("/").slice(0, -1).join("/");

export function Explorer() {
  const s = useStore();
  return <Tree files={s.files} active={s.active} onOpen={s.openFile} />;
}

/** The repository tree: grouped, with the imported folders, searchable by name and content. */
export function Tree({ files, active, onOpen }: { files: TreeFile[]; active: string; onOpen: (key: string) => void }) {
  const [query, setQuery] = useState("");
  const [closed, setClosed] = useState<Record<string, boolean>>({});
  const q = query.trim().toLowerCase();
  const matches = (f: TreeFile) => !q || f.path.toLowerCase().includes(q) || f.text.toLowerCase().includes(q);
  const folder = (key: string, label: string, depth: number, hint?: string) => (
    <button className={`node folder${depth ? "" : " group"}`} style={{ paddingLeft: 6 + depth * 14 }} aria-expanded={!closed[key]} onClick={() => setClosed({ ...closed, [key]: !closed[key] })}>
      <ChevronRight size={12} className="chev" /><span className="name">{label}</span>{hint && <small>{hint}</small>}
    </button>
  );
  const row = (f: TreeFile, depth: number) => {
    const name = f.path.split("/").pop()!, ext = name.split(".").pop()!.toLowerCase();
    return (
      <button key={f.key} className="node file" style={{ paddingLeft: 12 + depth * 14 }} aria-current={active === f.key} title={`${f.path}${f.role ? ` (${f.role.replace("_", " ")})` : ""}`} onClick={() => onOpen(f.key)}>
        <span className={`ext ext-${ext}`}>{ext}</span>
        <span className="name">{name}</span>
        {f.role === "entry_point" && <small>entry</small>}
        {f.group === "original" && <Lock size={10} className="lock" aria-label="read only" />}
      </button>
    );
  };
  return (
    <div className="explorer">
      <label className="search"><Search size={13} /><input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search files and content" aria-label="Search files" /></label>
      <div className="tree">
        {GROUPS.map((g) => {
          const inGroup = files.filter((f) => f.group === g.id && matches(f));
          if (g.id === "modern" && !inGroup.length && !q) return (
            <div key={g.id}>{folder(g.id, g.label, 0)}<p className="wf-await">Awaiting conversion. Extract the rules, then convert to Python.</p></div>
          );
          if (!inGroup.length) return null;
          const dirs = [...new Set(inGroup.map((f) => dirOf(f.path)))].sort();
          return (
            <div key={g.id}>
              {folder(g.id, g.label, 0, g.hint)}
              {!closed[g.id] && dirs.map((d) => (
                <div key={d}>
                  {d && folder(`${g.id}/${d}`, d, 1)}
                  {(!d || !closed[`${g.id}/${d}`]) && inGroup.filter((f) => dirOf(f.path) === d).map((f) => row(f, d ? 2 : 1))}
                </div>
              ))}
            </div>
          );
        })}
        {q && !files.some(matches) && <p className="note">No file matches "{query}".</p>}
      </div>
    </div>
  );
}
