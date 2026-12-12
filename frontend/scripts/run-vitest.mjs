// Windows workaround: a lowercase drive letter in the cwd (e.g. "c:\..." as VS Code
// terminals often use) makes Vitest load two module instances and fail with
// "failed to find the current suite". Normalize the drive letter, then run Vitest.
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import path from "node:path";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..")
  .replace(/^[a-z]:/, (d) => d.toUpperCase());
const r = spawnSync(process.execPath, [path.join(root, "node_modules/vitest/vitest.mjs"), "run", ...process.argv.slice(2)],
  { cwd: root, stdio: "inherit" });
process.exit(r.status ?? 1);
