/**
 * When a code cell last ran, and for how long: read from the cell's metadata, where the notebook file
 * keeps it. Quire's server writes the two times of nbformat's `execution` entry on every run;
 * JupyterLab ("record timing") writes the same entry, and the older ExecuteTime extension its own.
 */

import type { Cell } from "../protocol/types";

export interface RunTime {
  /** Unix milliseconds. */
  started: number;
  /** How long the run took; null when it has no end yet (it runs now, or it never got one). */
  seconds: number | null;
}

/** The first of the keys that holds a time, as Unix milliseconds. */
function timeAt(entry: unknown, keys: readonly string[]): number | null {
  if (typeof entry !== "object" || entry === null) return null;
  for (const key of keys) {
    const text = (entry as Record<string, unknown>)[key];
    const time = typeof text === "string" ? Date.parse(text) : Number.NaN;
    if (Number.isFinite(time)) return time;
  }
  return null;
}

const SOURCES = [
  { entry: "execution", started: ["shell.execute_reply.started", "iopub.execute_input", "iopub.status.busy"], ended: ["shell.execute_reply", "iopub.status.idle"] },
  { entry: "ExecuteTime", started: ["start_time"], ended: ["end_time"] },
] as const;

export function runTimeOf(cell: Cell): RunTime | null {
  for (const source of SOURCES) {
    const entry = cell.metadata[source.entry];
    const started = timeAt(entry, source.started);
    if (started === null) continue;
    const ended = timeAt(entry, source.ended);
    return { started, seconds: ended === null ? null : Math.max(0, ended - started) / 1000 };
  }
  return null;
}
