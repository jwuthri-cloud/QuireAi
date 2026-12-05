/**
 * The debugger on a code cell shown as static code (no editor open): its breakpoints and the paused line
 * are drawn over the code, and a click in the left margin sets or clears a breakpoint, as the editor's
 * gutter does (gutter.ts).
 */

import { type CSSProperties, type MouseEvent, type ReactNode, useEffect, useRef, useSyncExternalStore } from "react";
import { useClient } from "../sync/store";
import { toggled } from "./breakpoints";
import { placeOf } from "./link";

export interface CellDebug {
  /** Drawn inside the static code block, which is their frame. */
  marks: ReactNode;
  /** A press on the static code: true when it was in the margin and set or cleared a breakpoint. */
  press(event: MouseEvent<HTMLElement>): boolean;
}

/** Places a mark on a line: the style sheet turns the number into a distance from the top. */
function at(line: number): CSSProperties {
  return { "--line": line - 1 } as CSSProperties;
}

/** The 1-based line under a point of a code block, from its padding and line height. */
function lineAt(block: HTMLElement, clientY: number): number {
  const style = getComputedStyle(block);
  const top = block.getBoundingClientRect().top + parseFloat(style.paddingTop);
  return Math.max(1, Math.floor((clientY - top) / parseFloat(style.lineHeight)) + 1);
}

export function useCellDebug(cellId: string, source: string): CellDebug {
  const link = useClient().debug;
  const read = () => link.breakpoints.get(cellId);
  const lines = useSyncExternalStore(link.breakpoints.subscribe, read, read);
  const view = useSyncExternalStore(link.subscribe, link.getView, link.getView);
  const place = placeOf(view);
  const paused = place !== null && place.cell === cellId ? place : null;
  const bar = useRef<HTMLSpanElement>(null);

  // Claude or another tab changed the code: the breakpoints move with their lines.
  useEffect(() => link.breakpoints.follow(cellId, source), [link, cellId, source]);
  const stop = paused?.key ?? null; // a new stop, or another frame chosen: show its line
  useEffect(() => {
    if (stop !== null) bar.current?.scrollIntoView({ block: "nearest" });
  }, [stop]);

  const count = source.split("\n").length;
  const marks = (
    <>
      {paused !== null && paused.line <= count && (
        <span ref={bar} className="code-mark code-mark--paused" style={at(paused.line)} />
      )}
      {lines
        .filter((line) => line <= count)
        .map((line) => (
          <span key={line} className="code-mark code-mark--bp" style={at(line)} aria-label={`Breakpoint on line ${line}`} />
        ))}
    </>
  );

  return {
    marks,
    press(event) {
      const block = event.currentTarget;
      const margin = parseFloat(getComputedStyle(block).paddingLeft);
      if (event.button !== 0 || event.clientX - block.getBoundingClientRect().left > margin) return false;
      event.preventDefault();
      event.stopPropagation();
      const line = lineAt(block, event.clientY);
      if (line <= count) link.setLines(cellId, toggled(lines, line), source);
      return true;
    },
  };
}
