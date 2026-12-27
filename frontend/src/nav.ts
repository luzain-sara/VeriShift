import { useEffect, useState } from "react";

export const go = (path: string) => { window.location.hash = path; };

export interface Route { path: string; run: number | null; project: number | null }

/** `#/runs/12` and `#/runs/12/evidence` are links the previous interface handed out. */
export function parseRoute(hash: string): Route {
  const [raw, query = ""] = hash.replace(/^#/, "").split("?");
  const path = raw || "/";
  const old = /^\/runs\/(\d+)(\/evidence)?\/?$/.exec(path);
  if (old) return { path: old[2] ? "/assurance" : "/workspace", run: Number(old[1]), project: null };
  const q = new URLSearchParams(query);
  const id = (name: string) => (/^\d+$/.test(q.get(name) ?? "") ? Number(q.get(name)) : null);
  if (path === "/new") return { path: "/projects/new", run: null, project: null };
  return { path, run: id("run"), project: id("project") };
}

export function useRoute() {
  const [route, setRoute] = useState(() => parseRoute(window.location.hash));
  useEffect(() => {
    const on = () => { setRoute(parseRoute(window.location.hash)); window.scrollTo?.(0, 0); };
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return route;
}
