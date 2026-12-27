/* A multi-module candidate is one text (backend/app/bundle.py): a header naming the entry module, then
   `# verishift: file=<path>` sections. The whole text is what gets hashed, so editing one module must
   leave every other byte of it alone. */
const HEADER = /^# verishift: python-bundle entry=(\S+)\s*$/;
const MARKER = /^# verishift: file=(.*?)\s*$/;
export const SINGLE_PYTHON = "program.py";

export interface Module { path: string; text: string; /** lines of the whole source before the module's first */ offset: number }

interface Section { path: string; start: number; end: number }

function sections(source: string): { lines: string[]; parts: Section[] } | null {
  if (!source.startsWith("# verishift: python-bundle")) return null;
  const lines = source.replace(/\r\n/g, "\n").split("\n");
  if (!HEADER.test(lines[0])) return null;
  const parts: Section[] = [];
  lines.forEach((line, i) => {
    const m = MARKER.exec(line);
    if (!m) return;
    if (parts.length) parts[parts.length - 1].end = i;
    parts.push({ path: m[1], start: i + 1, end: lines.length });
  });
  return parts.length ? { lines, parts } : null;
}

const textOf = (lines: string[], p: Section) => lines.slice(p.start, p.end).join("\n") + (p.end < lines.length ? "\n" : "");

export function modulesOf(source: string): Module[] {
  const b = sections(source);
  if (!b) return [{ path: SINGLE_PYTHON, text: source, offset: 0 }];
  return b.parts.map((p) => ({ path: p.path, offset: p.start, text: textOf(b.lines, p) }));
}

export function withModule(source: string, path: string, text: string): string {
  const b = sections(source);
  if (!b) return text;
  const part = b.parts.find((p) => p.path === path);
  if (!part) return source;
  const body = text.replace(/\r\n/g, "\n").split("\n");
  // every module but the last ends where the next marker starts, so its final newline is that line break
  if (part.end < b.lines.length && body[body.length - 1] === "") body.pop();
  return [...b.lines.slice(0, part.start), ...body, ...b.lines.slice(part.end)].join("\n");
}

/** Which module, and which line of it, a line of the whole candidate belongs to. */
export function moduleLine(modules: Module[], line: number): { path: string; line: number } {
  const m = [...modules].reverse().find((x) => line > x.offset) ?? modules[0];
  return { path: m.path, line: line - m.offset };
}
