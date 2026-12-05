/** A thin strip on the edge of a part of the page. Drag it, or use the arrow keys, to resize that part;
 * a double click gives the part its own size back. The sizes are kept in the browser. */

import { type PointerEvent, useState } from "react";

const KEY_STEP = 24; // px for one arrow key press

/** A size kept in the browser, or null when there is none (the part then has its own size). */
export function storedSize(key: string): number | null {
  try {
    return parseSize(localStorage.getItem(key));
  } catch {
    return null; // storage blocked
  }
}

export function parseSize(text: string | null): number | null {
  const size = text === null ? Number.NaN : Number(text);
  return Number.isFinite(size) && size > 0 ? Math.round(size) : null;
}

export function rememberSize(key: string, size: number | null): void {
  try {
    if (size === null) localStorage.removeItem(key);
    else localStorage.setItem(key, String(Math.round(size)));
  } catch {
    // Storage blocked: the size lasts for this visit only.
  }
}

/** The arrow keys that make the part larger and smaller. A part after the strip (a panel on the right,
 * a drawer at the bottom) grows as the strip moves left or up; a part before it grows the other way. */
export function resizeKeys(axis: "x" | "y", partBefore: boolean): { grow: string; shrink: string } {
  const [back, forward] = axis === "x" ? ["ArrowLeft", "ArrowRight"] : ["ArrowUp", "ArrowDown"];
  return partBefore ? { grow: forward, shrink: back } : { grow: back, shrink: forward };
}

interface ResizerProps {
  /** "x": a vertical strip that changes a width. "y": a horizontal strip that changes a height. */
  axis: "x" | "y";
  /** Where the strip lies on the page: a class of the style sheet. */
  place: string;
  /** The part is before the strip (a sidebar on the left). Without it, the part is after the strip. */
  partBefore?: boolean;
  label: string;
  /** The size the part has now, in px: the arrow keys start from it. */
  measure(): number;
  /** The size the part takes when the pointer is at this place. */
  sizeAt(pointer: { clientX: number; clientY: number }): number;
  /** Called while the strip moves, and with null for "its own size". */
  onResize(size: number | null): void;
}

export function Resizer({ axis, place, partBefore = false, label, measure, sizeAt, onResize }: ResizerProps) {
  const [dragging, setDragging] = useState(false);

  const start = (event: PointerEvent<HTMLDivElement>) => {
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    // Frames and the terminal would take the pointer, and a drag would select text: off while dragging.
    document.body.classList.add("is-resizing");
    setDragging(true);
  };
  const stop = () => {
    document.body.classList.remove("is-resizing");
    setDragging(false);
  };
  const { grow, shrink } = resizeKeys(axis, partBefore);

  return (
    <div
      className={`resizer resizer--${axis} ${place}${dragging ? " is-dragging" : ""}`}
      role="separator"
      aria-orientation={axis === "x" ? "vertical" : "horizontal"}
      aria-label={label}
      title={`${label}. Drag, or double click for the usual size.`}
      tabIndex={0}
      onPointerDown={start}
      onPointerMove={(event) => dragging && onResize(sizeAt(event))}
      onPointerUp={stop}
      onPointerCancel={stop}
      onDoubleClick={() => onResize(null)}
      onKeyDown={(event) => {
        if (event.key !== grow && event.key !== shrink) return;
        event.preventDefault();
        event.stopPropagation(); // the arrow is the strip's here, not a command of the notebook as well
        onResize(measure() + (event.key === grow ? KEY_STEP : -KEY_STEP));
      }}
    />
  );
}
