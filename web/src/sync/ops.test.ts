import { describe, expect, it } from "vitest";
import type { Cell, Output } from "../protocol/types";
import { OpError, applyOp, applyOps, flagsOf } from "./ops";

function cell(id: string, extra: Partial<Cell> = {}): Cell {
  return {
    id,
    kind: "code",
    source: "",
    outputs: [],
    execution_count: null,
    metadata: {},
    attachments: null,
    rev: 0,
    out_rev: 0,
    ...extra,
  };
}

const stream = (text: string): Output => ({ output_type: "stream", name: "stdout", text });

describe("applyOp", () => {
  it("inserts, moves and deletes like the server", () => {
    let cells = [cell("a"), cell("b"), cell("c")];
    cells = applyOp(cells, { type: "cell.insert", index: 1, cell: cell("x") });
    expect(cells.map((c) => c.id)).toEqual(["a", "x", "b", "c"]);
    cells = applyOp(cells, { type: "cell.move", id: "a", index: 3 });
    expect(cells.map((c) => c.id)).toEqual(["x", "b", "c", "a"]);
    cells = applyOp(cells, { type: "cell.delete", id: "b" });
    expect(cells.map((c) => c.id)).toEqual(["x", "c", "a"]);
  });

  it("rejects ops that do not fit the document", () => {
    const cells = [cell("a")];
    expect(() => applyOp(cells, { type: "cell.insert", index: 0, cell: cell("a") })).toThrow(OpError);
    expect(() => applyOp(cells, { type: "cell.insert", index: 2, cell: cell("b") })).toThrow(OpError);
    expect(() => applyOp(cells, { type: "cell.move", id: "a", index: 1 })).toThrow(OpError);
    expect(() => applyOp(cells, { type: "cell.delete", id: "nope" })).toThrow(OpError);
    expect(() => applyOp(cells, { type: "out.replace", id: "a", index: 0, output: stream("x") })).toThrow(OpError);
  });

  it("bumps rev for source and kind, out_rev for outputs, neither for flags", () => {
    const before = [cell("a", { outputs: [stream("1")], execution_count: 3 })];
    const edited = applyOp(before, { type: "cell.source", id: "a", source: "x = 1" })[0]!;
    expect([edited.source, edited.rev, edited.out_rev]).toEqual(["x = 1", 1, 0]);
    expect(before[0]!.source).toBe("");

    const flagged = applyOp(before, { type: "cell.meta", id: "a", patch: { pinned: true } })[0]!;
    expect([flagsOf(flagged).pinned, flagged.rev, flagged.out_rev]).toEqual([true, 0, 0]);
    const cleared = applyOp([flagged], { type: "cell.meta", id: "a", patch: { pinned: null } })[0]!;
    expect(cleared.metadata).toEqual({});

    const counted = applyOp(before, { type: "cell.exec_count", id: "a", count: 4 })[0]!;
    expect([counted.execution_count, counted.rev, counted.out_rev]).toEqual([4, 0, 1]);
  });

  it("keeps the times of a run where nbformat keeps them, like the server", () => {
    const stale = { "iopub.status.idle": "2020-01-01T00:00:00.000000Z" };
    const before = [cell("a", { metadata: { tags: ["keep"], execution: stale } })];
    const started = applyOp(before, { type: "cell.timing", id: "a", started: "2026-12-05T16:00:00.000000Z", ended: null })[0]!;
    expect(started.metadata).toEqual({ tags: ["keep"], execution: { "iopub.execute_input": "2026-12-05T16:00:00.000000Z" } });
    const ended = applyOp([started], {
      type: "cell.timing",
      id: "a",
      started: "2026-12-05T16:00:00.000000Z",
      ended: "2026-12-05T16:00:02.500000Z",
    })[0]!;
    expect(ended.metadata.execution).toEqual({
      "iopub.execute_input": "2026-12-05T16:00:00.000000Z",
      "shell.execute_reply": "2026-12-05T16:00:02.500000Z",
    });
    expect([ended.rev, ended.out_rev]).toEqual([0, 2]);
    expect(before[0]!.metadata.execution).toBe(stale);
  });

  it("drops outputs when a code cell becomes another kind", () => {
    const before = [cell("a", { outputs: [stream("1")], execution_count: 3 })];
    const prose = applyOp(before, { type: "cell.kind", id: "a", kind: "markdown" })[0]!;
    expect(prose).toMatchObject({ kind: "markdown", outputs: [], execution_count: null, rev: 1, out_rev: 1 });
    const plain = applyOp([cell("b")], { type: "cell.kind", id: "b", kind: "markdown" })[0]!;
    expect([plain.rev, plain.out_rev]).toEqual([1, 0]);
  });

  it("rewrites the tail of a stream, counting in code points", () => {
    const cells = applyOps(
      [cell("a")],
      [
        { type: "out.append", id: "a", output: stream("1/3") },
        { type: "out.stream", id: "a", index: 0, keep: 0, text: "2/3" },
        { type: "out.stream", id: "a", index: 0, keep: 3, text: "\ndone" },
      ],
    );
    expect(cells[0]!.outputs).toEqual([stream("2/3\ndone")]);
    expect(cells[0]!.out_rev).toBe(3);

    const emoji = applyOp([cell("b", { outputs: [stream("🙂ab")] })], {
      type: "out.stream",
      id: "b",
      index: 0,
      keep: 2,
      text: "!",
    });
    expect(emoji[0]!.outputs).toEqual([stream("🙂a!")]);
    expect(() =>
      applyOp([cell("c", { outputs: [stream("ab")] })], { type: "out.stream", id: "c", index: 0, keep: 3, text: "" }),
    ).toThrow(OpError);
  });

  it("replaces all outputs with out.set", () => {
    const next = applyOp([cell("a")], { type: "out.set", id: "a", outputs: [stream("x")], execution_count: 7 })[0]!;
    expect(next).toMatchObject({ outputs: [stream("x")], execution_count: 7, out_rev: 1 });
  });
});
