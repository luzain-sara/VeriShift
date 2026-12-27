/* Page tabs whose pill slides between views, after KokonutUI's Swipe Tabs. */
import { useLayoutEffect, useRef, type ReactNode } from "react";

let last: { x: number; width: number } | null = null; // survives the header being swapped

export function ViewTabs({ route, views, badge }: { route: string; views: readonly (readonly [string, string])[]; badge?: ReactNode }) {
  const pill = useRef<HTMLSpanElement>(null);
  useLayoutEffect(() => {
    const el = pill.current;
    const tab = el?.parentElement?.querySelector<HTMLElement>("[aria-current]");
    if (!el || !tab) return;
    const place = (p: { x: number; width: number }) => { el.style.transform = `translateX(${p.x}px)`; el.style.width = `${p.width}px`; };
    const to = { x: tab.offsetLeft, width: tab.offsetWidth };
    if (!el.style.width) { el.style.transition = "none"; place(last ?? to); void el.offsetWidth; el.style.transition = ""; }
    place(to);
    last = to;
  });
  return (
    <nav className="views vt" aria-label="Views">
      <span ref={pill} className="vt-pill" aria-hidden="true" />
      {views.map(([path, label]) => <a key={path} href={`#${path}`} aria-current={route === path ? "page" : undefined}>{label}{path.startsWith("/assurance") && badge}</a>)}
    </nav>
  );
}
