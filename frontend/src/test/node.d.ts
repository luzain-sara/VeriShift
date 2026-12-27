// The only Node API a test uses, so the project needs no Node type package.
declare module "node:fs" {
  export function readdirSync(path: string): string[];
  export function readFileSync(path: string, encoding: "utf8"): string;
}
declare const process: { stdout: { write(text: string): void } };
