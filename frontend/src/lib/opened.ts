/* The backend does not record when a project was opened, so this browser does. */
const KEY = "vs.opened";
const all = (): Record<string, string> => { try { return JSON.parse(localStorage.getItem(KEY) ?? "{}"); } catch { return {}; } };
export const markOpened = (id: number) => localStorage.setItem(KEY, JSON.stringify({ ...all(), [id]: new Date().toISOString() }));
export const lastOpened = (id: number) => {
  const at = all()[id];
  if (!at) return "Not yet";
  const date = new Date(at);
  return date.toDateString() === new Date().toDateString() ? "Today" : date.toLocaleDateString();
};

/** The file Overview asked the Code view to open. */
export const wanted = { path: null as string | null };
