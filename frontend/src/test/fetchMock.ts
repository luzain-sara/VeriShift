import { vi } from "vitest";

type Handler = (body: unknown, init: RequestInit) => { status?: number; json: unknown };

/** Route table keyed by "METHOD /path". Records every call. Never touches a real backend. */
export function mockFetch(routes: Record<string, Handler | unknown>) {
  const calls: { method: string; path: string; body: unknown }[] = [];
  const fn = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const method = (init.method ?? "GET").toUpperCase();
    const path = String(input);
    const body = init.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ method, path, body });
    const r = routes[`${method} ${path}`];
    if (r === undefined) return new Response(JSON.stringify({ detail: `no mock for ${method} ${path}` }), { status: 404 });
    const out = typeof r === "function" ? (r as Handler)(body, init) : { json: r };
    return new Response(JSON.stringify(out.json), { status: out.status ?? 200, headers: { "content-type": "application/json" } });
  });
  vi.stubGlobal("fetch", fn);
  return calls;
}
