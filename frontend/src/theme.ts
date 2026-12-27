/* One light/dark preference for the site, the workspace and the editor. */
import { useSyncExternalStore } from "react";

export type Mode = "light" | "dark";
const KEY = "vs.theme";
const stored = () => { const v = localStorage.getItem(KEY); return v === "light" || v === "dark" ? v : null; };
let pageDefault: Mode = "light";
const listeners = new Set<() => void>();
const current = (): Mode => stored() ?? pageDefault;
const apply = () => { document.documentElement.dataset.theme = current(); document.documentElement.style.colorScheme = current(); listeners.forEach((f) => f()); };
const subscribe = (f: () => void) => { listeners.add(f); return () => { listeners.delete(f); }; };

/** Until the visitor chooses, the public pages are light and the workspace dark. */
export const setPageDefault = (m: Mode) => { pageDefault = m; apply(); };
export const toggleTheme = () => { localStorage.setItem(KEY, current() === "dark" ? "light" : "dark"); apply(); };
export const useTheme = () => useSyncExternalStore(subscribe, current);
