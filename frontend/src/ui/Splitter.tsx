import { useCallback, useState } from "react";

export function useSize(key: string, initial: () => number, min: number, max: number) {
  const clamp = (n: number) => Math.min(max, Math.max(min, n));
  const [size, setSize] = useState(() => clamp(Number(localStorage.getItem(key)) || initial()));
  const update = useCallback((n: number) => {
    const v = Math.min(max, Math.max(min, n));
    setSize(v);
    localStorage.setItem(key, String(v));
  }, [key, min, max]);
  return [size, update] as const;
}

/** Drag or use arrow keys. `dir` is +1 when dragging right/down grows the panel. */
export function Splitter({ axis, size, onSize, dir, label }: {
  axis: "x" | "y"; size: number; onSize: (n: number) => void; dir: 1 | -1; label: string;
}) {
  return (
    <div
      className={`splitter splitter-${axis}`}
      role="separator" tabIndex={0} aria-label={label}
      aria-orientation={axis === "x" ? "vertical" : "horizontal"} aria-valuenow={Math.round(size)}
      onPointerDown={(e) => {
        e.preventDefault();
        const el = e.currentTarget;
        const start = axis === "x" ? e.clientX : e.clientY;
        const from = size;
        el.setPointerCapture(e.pointerId);
        const move = (ev: PointerEvent) => onSize(from + dir * ((axis === "x" ? ev.clientX : ev.clientY) - start));
        const up = () => { el.removeEventListener("pointermove", move); el.removeEventListener("pointerup", up); el.removeEventListener("pointercancel", up); };
        el.addEventListener("pointermove", move);
        el.addEventListener("pointerup", up);
        el.addEventListener("pointercancel", up);
      }}
      onKeyDown={(e) => {
        const grow = axis === "x" ? "ArrowRight" : "ArrowDown";
        const shrink = axis === "x" ? "ArrowLeft" : "ArrowUp";
        if (e.key === grow || e.key === shrink) { e.preventDefault(); onSize(size + dir * (e.key === grow ? 16 : -16)); }
      }}
    />
  );
}
