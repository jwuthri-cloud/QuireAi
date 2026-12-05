/**
 * Which cell of the committed notebook is which cell of the notebook now. Pure.
 *
 * First by cell id (nbformat 4.5). The cells left over, which have no id in common (a notebook saved
 * before 4.5 gets new ids each time it is read, and another tool may give new ids), are aligned by
 * source: the longest common subsequence of equal sources, then, between two such anchors, cells of the
 * same kind whose sources are mostly alike, in order; last, equal sources in other places (cells that
 * moved).
 */

import type { Cell } from "../protocol/types";
import { diffLines } from "../lib/diff";

export interface Pair {
  /** The index in the committed notebook. */
  head: number;
  /** The index in the notebook now. */
  now: number;
}

/** Below this share of common lines, two cells are not one cell that changed. */
export const ALIKE = 0.5;

/** The share of lines two sources have in common, from 0 to 1. */
export function likeness(a: string, b: string): number {
  if (a === b) return 1;
  const lines = diffLines(a, b);
  const same = lines.filter((line) => line.kind === "same").length;
  const total = a.split("\n").length + b.split("\n").length;
  return (2 * same) / total;
}

/** Ids that each side has exactly once: a repeated id says nothing about which cell is which. */
function uniqueIds(cells: readonly Cell[]): Map<string, number> {
  const seen = new Map<string, number>();
  const repeated = new Set<string>();
  cells.forEach((cell, index) => {
    if (seen.has(cell.id)) repeated.add(cell.id);
    seen.set(cell.id, index);
  });
  for (const id of repeated) seen.delete(id);
  return seen;
}

/** The longest common subsequence of `a` and `b` under `same`, as pairs of indices into them. */
function commonSubsequence<T>(a: readonly T[], b: readonly T[], same: (x: T, y: T) => boolean): [number, number][] {
  const lcs = Array.from({ length: a.length + 1 }, () => new Array<number>(b.length + 1).fill(0));
  for (let i = a.length - 1; i >= 0; i--) {
    for (let j = b.length - 1; j >= 0; j--) {
      lcs[i]![j] = same(a[i]!, b[j]!) ? lcs[i + 1]![j + 1]! + 1 : Math.max(lcs[i + 1]![j]!, lcs[i]![j + 1]!);
    }
  }
  const pairs: [number, number][] = [];
  let i = 0;
  let j = 0;
  while (i < a.length && j < b.length) {
    if (same(a[i]!, b[j]!)) pairs.push([i++, j++]);
    else if (lcs[i + 1]![j]! >= lcs[i]![j + 1]!) i++;
    else j++;
  }
  return pairs;
}

/** Pairs, in order, the cells of one gap between two anchors that are the same kind and mostly alike. */
function pairAlike(head: readonly Cell[], now: readonly Cell[], heads: number[], nows: number[]): Pair[] {
  const pairs: Pair[] = [];
  let from = 0;
  for (const h of heads) {
    for (let k = from; k < nows.length; k++) {
      const n = nows[k]!;
      if (head[h]!.kind === now[n]!.kind && likeness(head[h]!.source, now[n]!.source) >= ALIKE) {
        pairs.push({ head: h, now: n });
        from = k + 1;
        break;
      }
    }
  }
  return pairs;
}

/** The cells that are one cell in both notebooks, sorted by their place now. */
export function matchCells(head: readonly Cell[], now: readonly Cell[]): Pair[] {
  const headIds = uniqueIds(head);
  const nowIds = uniqueIds(now);
  const pairs: Pair[] = [];
  for (const [id, n] of nowIds) {
    const h = headIds.get(id);
    if (h !== undefined) pairs.push({ head: h, now: n });
  }

  const pairedHead = new Set(pairs.map((pair) => pair.head));
  const pairedNow = new Set(pairs.map((pair) => pair.now));
  const restHead = head.map((_, index) => index).filter((index) => !pairedHead.has(index));
  const restNow = now.map((_, index) => index).filter((index) => !pairedNow.has(index));
  const anchors = commonSubsequence(restHead, restNow, (h, n) => head[h]!.source === now[n]!.source);

  // The gaps before, between and after the anchors.
  let h0 = 0;
  let n0 = 0;
  for (const [hi, ni] of [...anchors, [restHead.length, restNow.length] as [number, number]]) {
    pairs.push(...pairAlike(head, now, restHead.slice(h0, hi), restNow.slice(n0, ni)));
    if (hi < restHead.length) pairs.push({ head: restHead[hi]!, now: restNow[ni]! });
    h0 = hi + 1;
    n0 = ni + 1;
  }

  // A cell that moved crosses the anchors, so the passes above leave it out: pair equal sources left over.
  const taken = new Set(pairs.map((pair) => pair.now));
  const takenHead = new Set(pairs.map((pair) => pair.head));
  for (const h of restHead) {
    if (takenHead.has(h)) continue;
    const n = restNow.find((index) => !taken.has(index) && now[index]!.source === head[h]!.source);
    if (n !== undefined) {
      pairs.push({ head: h, now: n });
      taken.add(n);
    }
  }
  return pairs.sort((a, b) => a.now - b.now);
}

/**
 * The pairs whose cell moved: those outside the longest run of pairs that keeps the committed order.
 * `pairs` must be sorted by their place now.
 */
export function movedPairs(pairs: readonly Pair[]): Set<Pair> {
  // Longest increasing subsequence of the committed places, O(n²): notebooks have hundreds of cells at most.
  const length = pairs.map(() => 1);
  const before = pairs.map(() => -1);
  let best = -1;
  pairs.forEach((pair, i) => {
    for (let j = 0; j < i; j++) {
      if (pairs[j]!.head < pair.head && length[j]! + 1 > length[i]!) {
        length[i] = length[j]! + 1;
        before[i] = j;
      }
    }
    if (best === -1 || length[i]! > length[best]!) best = i;
  });
  const kept = new Set<number>();
  for (let i = best; i !== -1; i = before[i]!) kept.add(i);
  return new Set(pairs.filter((_, index) => !kept.has(index)));
}
