/** Applies a unified diff. Null when it does not fit the text, so that nothing is shown that was not proposed. */
export function applyDiff(source: string, diff: string): string | null {
  const from = source.split("\n"), out: string[] = [], lines = diff.split("\n");
  let at = 0, hunks = 0;
  for (let i = 0; i < lines.length; i++) {
    const head = /^@@ -(\d+)(?:,(\d+))? \+\d+(?:,(\d+))? @@/.exec(lines[i]);
    if (!head) continue;
    let old = Number(head[2] ?? 1), next = Number(head[3] ?? 1);
    const start = old ? Number(head[1]) - 1 : Number(head[1]);
    if (start < at) return null;
    out.push(...from.slice(at, start));
    at = start;
    while (old > 0 || next > 0) {
      const line = lines[++i];
      if (line === undefined) return null;
      const mark = line[0], text = line.slice(1);
      if (mark === "+") { out.push(text); next--; continue; }
      if ((mark !== " " && mark !== "-") || from[at] !== text) return null;
      at++; old--;
      if (mark === " ") { out.push(text); next--; }
    }
    hunks++;
  }
  return hunks ? [...out, ...from.slice(at)].join("\n") : null;
}
