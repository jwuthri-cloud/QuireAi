/**
 * The changes of a notebook against a commit, cell by cell. Pure: the committed cells and the cells now
 * go in, the rows to show and their counts come out.
 */

import { type DiffLine, diffLines } from "../lib/diff";
import type { Cell } from "../protocol/types";
import { matchCells, movedPairs } from "./match";

/** Cell metadata that describes a run, not the cell. The same keys as TRANSIENT_CELL_METADATA in quire/doc/strip.py. */
const TRANSIENT_METADATA = new Set(["execution", "ExecuteTime"]);

export type CellChange = "added" | "removed" | "changed" | "same";

export interface CellRow {
  change: CellChange;
  /** The cell is in another place, among the cells that are in both. */
  moved: boolean;
  /** The cell in the commit; null for an added cell. */
  head: Cell | null;
  /** The cell now; null for a removed cell. */
  now: Cell | null;
  /** The line diff of the source, when the source changed. */
  source: DiffLine[] | null;
  kindChanged: boolean;
  metadataChanged: boolean;
  /** The outputs or the execution count changed. Never set when the commits have no outputs. */
  outputsChanged: boolean;
}

export interface DiffCounts {
  added: number;
  removed: number;
  changed: number;
  moved: number;
  /** Neither changed nor moved. */
  same: number;
}

export interface NotebookDiff {
  rows: CellRow[];
  counts: DiffCounts;
}

/** JSON with the keys of each object sorted: equal values give equal text. */
function stable(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(stable).join(",")}]`;
  if (value !== null && typeof value === "object") {
    const entries = Object.entries(value as Record<string, unknown>).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
    return `{${entries.map(([key, item]) => `${JSON.stringify(key)}:${stable(item)}`).join(",")}}`;
  }
  return JSON.stringify(value) ?? "null";
}

function lasting(metadata: Record<string, unknown>): Record<string, unknown> {
  return Object.fromEntries(Object.entries(metadata).filter(([key]) => !TRANSIENT_METADATA.has(key)));
}

function compare(head: Cell, now: Cell, moved: boolean, stripsOutputs: boolean): CellRow {
  const sourceChanged = head.source !== now.source;
  const kindChanged = head.kind !== now.kind;
  const metadataChanged = stable(lasting(head.metadata)) !== stable(lasting(now.metadata));
  const outputsChanged =
    !stripsOutputs &&
    (stable(head.outputs) !== stable(now.outputs) || head.execution_count !== now.execution_count);
  const changed = sourceChanged || kindChanged || metadataChanged || outputsChanged;
  return {
    change: changed ? "changed" : "same",
    moved,
    head,
    now,
    source: sourceChanged ? diffLines(head.source, now.source) : null,
    kindChanged,
    metadataChanged,
    outputsChanged,
  };
}

function lone(change: "added" | "removed", cell: Cell): CellRow {
  return {
    change,
    moved: false,
    head: change === "removed" ? cell : null,
    now: change === "added" ? cell : null,
    source: null,
    kindChanged: false,
    metadataChanged: false,
    outputsChanged: false,
  };
}

/**
 * The rows, in the order of the notebook now. A removed cell comes right after the cell that was above
 * it in the commit (at the top when none was). `stripsOutputs`: the commits have no outputs (Quire's
 * clean filter), so outputs are not compared.
 */
export function notebookDiff(head: readonly Cell[], now: readonly Cell[], stripsOutputs: boolean): NotebookDiff {
  const pairs = matchCells(head, now);
  const moved = movedPairs(pairs);
  const byNow = new Map(pairs.map((pair) => [pair.now, pair]));
  const placeOfHead = new Map(pairs.map((pair) => [pair.head, pair.now]));

  // Each removed cell, under the place now of the nearest committed cell above it that is still there.
  const removedAfter = new Map<number, Cell[]>();
  let anchor = -1;
  head.forEach((cell, index) => {
    const place = placeOfHead.get(index);
    if (place !== undefined) anchor = place;
    else removedAfter.set(anchor, [...(removedAfter.get(anchor) ?? []), cell]);
  });

  const rows: CellRow[] = (removedAfter.get(-1) ?? []).map((cell) => lone("removed", cell));
  now.forEach((cell, index) => {
    const pair = byNow.get(index);
    rows.push(pair === undefined ? lone("added", cell) : compare(head[pair.head]!, cell, moved.has(pair), stripsOutputs));
    for (const gone of removedAfter.get(index) ?? []) rows.push(lone("removed", gone));
  });

  const counts: DiffCounts = { added: 0, removed: 0, changed: 0, moved: 0, same: 0 };
  for (const row of rows) {
    if (row.change !== "same") counts[row.change]++;
    if (row.moved) counts.moved++;
    if (row.change === "same" && !row.moved) counts.same++;
  }
  return { rows, counts };
}

/** The cells as the editor shows them now: the text typed and not yet sent counts. */
export function cellsNow(cells: readonly Cell[], drafts: Readonly<Record<string, string>>): Cell[] {
  return cells.map((cell) => (drafts[cell.id] === undefined ? cell : { ...cell, source: drafts[cell.id]! }));
}
