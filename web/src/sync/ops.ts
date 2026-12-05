/** Applies document ops exactly as the server does (`doc/ops.py: apply`), without mutating the input. */

import type { ArmRef, Cell, Op, Output, QuireFlags } from "../protocol/types";

export const QUIRE = "quire";

/** The op does not fit the document: the two sides are out of sync. */
export class OpError extends Error {}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function flagsOf(cell: Cell): QuireFlags {
  const flags = cell.metadata[QUIRE];
  return isRecord(flags) ? (flags as QuireFlags) : {};
}

/** The cell as a cell of that arm, or as a cell of no arm (null). A copy is never the header of a block. */
export function withArm(cell: Cell, arm: ArmRef | null): Cell {
  const { arm: _arm, arms: _arms, ...flags } = flagsOf(cell);
  const { [QUIRE]: _flags, ...metadata } = cell.metadata;
  const quire = arm === null ? flags : { ...flags, arm };
  return { ...cell, metadata: Object.keys(quire).length === 0 ? metadata : { ...metadata, [QUIRE]: quire } };
}

const SURROGATE = /[\uD800-\uDFFF]/;

/**
 * The first `count` code points of `text`. The server counts in code points (Python `str`), JavaScript
 * in UTF-16 units: they differ as soon as the text holds an emoji.
 */
function headCodePoints(text: string, count: number): string {
  if (!SURROGATE.test(text)) {
    if (count > text.length) throw new OpError(`stream keep ${count} out of range`);
    return text.slice(0, count);
  }
  const points = Array.from(text);
  if (count > points.length) throw new OpError(`stream keep ${count} out of range`);
  return points.slice(0, count).join("");
}

function outputAt(cell: Cell, index: number): Output {
  const output = cell.outputs[index];
  if (index < 0 || output === undefined) throw new OpError(`cell '${cell.id}' has no output at index ${index}`);
  return output;
}

function withOutputs(cell: Cell, outputs: Output[], executionCount = cell.execution_count): Cell {
  return { ...cell, outputs, execution_count: executionCount, out_rev: cell.out_rev + 1 };
}

function applyToCell(cell: Cell, op: Exclude<Op, { type: "cell.insert" | "cell.delete" | "cell.move" }>): Cell {
  switch (op.type) {
    case "cell.source":
      return { ...cell, source: op.source, rev: cell.rev + 1 };
    case "cell.kind": {
      // Only code cells carry outputs in nbformat: a change to another kind drops them.
      const drops = op.kind !== "code" && (cell.outputs.length > 0 || cell.execution_count !== null);
      const base = drops ? withOutputs(cell, [], null) : cell;
      return { ...base, kind: op.kind, rev: cell.rev + 1 };
    }
    case "cell.meta": {
      const flags: Record<string, unknown> = { ...flagsOf(cell) };
      for (const [key, value] of Object.entries(op.patch)) {
        if (value === null) delete flags[key];
        else flags[key] = value;
      }
      const metadata = { ...cell.metadata };
      if (Object.keys(flags).length > 0) metadata[QUIRE] = flags;
      else delete metadata[QUIRE];
      return { ...cell, metadata };
    }
    case "cell.exec_count":
      return withOutputs(cell, cell.outputs, op.count);
    case "cell.timing": {
      // Where nbformat keeps the times of a run. The whole entry: times of an earlier run say nothing now.
      const execution: Record<string, string> = { "iopub.execute_input": op.started };
      if (op.ended !== null) execution["shell.execute_reply"] = op.ended;
      return { ...withOutputs(cell, cell.outputs), metadata: { ...cell.metadata, execution } };
    }
    case "out.clear":
      return withOutputs(cell, []);
    case "out.append":
      return withOutputs(cell, [...cell.outputs, op.output]);
    case "out.replace": {
      outputAt(cell, op.index);
      return withOutputs(cell, cell.outputs.with(op.index, op.output));
    }
    case "out.stream": {
      const output = outputAt(cell, op.index);
      if (output.output_type !== "stream") {
        throw new OpError(`output ${op.index} of cell '${cell.id}' is not a stream`);
      }
      if (op.keep < 0) throw new OpError(`stream keep ${op.keep} out of range`);
      const text = headCodePoints(output.text, op.keep) + op.text;
      return withOutputs(cell, cell.outputs.with(op.index, { ...output, text }));
    }
    case "out.set":
      return withOutputs(cell, op.outputs, op.execution_count);
  }
}

export function applyOp(cells: readonly Cell[], op: Op): Cell[] {
  if (op.type === "cell.insert") {
    if (cells.some((cell) => cell.id === op.cell.id)) throw new OpError(`cell id '${op.cell.id}' already exists`);
    if (op.index < 0 || op.index > cells.length) throw new OpError(`insert index ${op.index} out of range`);
    return cells.toSpliced(op.index, 0, op.cell);
  }
  const index = cells.findIndex((cell) => cell.id === op.id);
  const cell = cells[index];
  if (cell === undefined) throw new OpError(`no cell with id '${op.id}'`);
  if (op.type === "cell.delete") return cells.toSpliced(index, 1);
  if (op.type === "cell.move") {
    if (op.index < 0 || op.index >= cells.length) throw new OpError(`move index ${op.index} out of range`);
    return cells.toSpliced(index, 1).toSpliced(op.index, 0, cell);
  }
  return cells.with(index, applyToCell(cell, op));
}

export function applyOps(cells: Cell[], ops: readonly Op[]): Cell[] {
  return ops.reduce(applyOp, cells);
}
