/**
 * Breakpoints: 1-based lines of code cells. The page keeps them, per cell; they are not in the notebook
 * file. They follow their line through edits: an open editor maps them through its own changes
 * (gutter.ts), and a change made elsewhere (Claude, another tab) moves them by a diff of the lines.
 */

import { diffLines } from "../lib/diff";

export type Lines = readonly number[];

const NONE: Lines = Object.freeze([]);

function tidy(lines: Iterable<number>): number[] {
  return [...new Set(lines)].sort((a, b) => a - b);
}

export function sameLines(a: Lines, b: Lines): boolean {
  return a.length === b.length && a.every((line, index) => line === b[index]);
}

/** The lines with `line` added, or taken away when it was there. */
export function toggled(lines: Lines, line: number): number[] {
  return lines.includes(line) ? lines.filter((each) => each !== line) : tidy([...lines, line]);
}

/**
 * Where the lines of `before` are in `after`. A line that stayed keeps its breakpoint at its new number.
 * Where lines were changed, the first changed line takes the breakpoint of the first line it replaced,
 * and so on; a line that was only removed takes its breakpoint with it.
 */
export function mapLines(lines: Lines, before: string, after: string): number[] {
  if (lines.length === 0 || before === after) return [...lines];
  const moved = new Map<number, number>();
  let old = 0;
  let now = 0;
  let removed: number[] = [];
  let added: number[] = [];
  const pair = () => {
    removed.forEach((line, index) => {
      if (index < added.length) moved.set(line, added[index]!);
    });
    removed = [];
    added = [];
  };
  for (const line of diffLines(before, after)) {
    if (line.kind === "same") {
      pair();
      old += 1;
      now += 1;
      moved.set(old, now);
    } else if (line.kind === "del") {
      old += 1;
      removed.push(old);
    } else {
      now += 1;
      added.push(now);
    }
  }
  pair();
  return tidy(lines.flatMap((line) => moved.get(line) ?? []));
}

/** The breakpoints of every cell of one notebook, with the text each set of lines was counted on. */
export class BreakpointStore {
  private readonly lines = new Map<string, Lines>();
  private readonly texts = new Map<string, string>();
  private readonly listeners = new Set<() => void>();

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  /** The lines of a cell: the same array until they change. */
  get(cellId: string): Lines {
    return this.lines.get(cellId) ?? NONE;
  }

  /** Every cell that has breakpoints, with its lines. */
  all(): Record<string, number[]> {
    return Object.fromEntries([...this.lines].map(([cellId, lines]) => [cellId, [...lines]]));
  }

  /** Replaces the lines of a cell, counted on `text`. */
  set(cellId: string, lines: Lines, text: string): void {
    this.texts.set(cellId, text);
    const next = tidy(lines);
    if (sameLines(next, this.get(cellId))) return;
    if (next.length === 0) this.lines.delete(cellId);
    else this.lines.set(cellId, Object.freeze(next));
    for (const listener of this.listeners) listener();
  }

  /** The source of a cell as it is now: its lines move by a diff from the text they were counted on. */
  follow(cellId: string, text: string): void {
    const before = this.texts.get(cellId);
    if (before === undefined || before === text) return;
    this.set(cellId, mapLines(this.get(cellId), before, text), text);
  }
}
