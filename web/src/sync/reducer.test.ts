import { describe, expect, it } from "vitest";
import type { ContextReport, ServerMessage } from "../protocol/types";
import { type NotebookState, SyncError, reduce, turnsByCell } from "./reducer";
import { makeCell, makeSnapshot, makeTurn } from "./testing";

function fold(messages: ServerMessage[], start: NotebookState | null = null): NotebookState {
  let state = start;
  for (const message of messages) state = reduce(state, message);
  if (state === null) throw new Error("no messages");
  return state;
}

describe("reduce", () => {
  it("starts from a snapshot and refuses anything before it", () => {
    const state = fold([makeSnapshot([makeCell("a")], { rev: 4 })]);
    expect([state.conn, state.rev, state.cells.length]).toEqual(["me", 4, 1]);
    expect(() => reduce(null, { t: "runtime", runtime: state.runtime })).toThrow(SyncError);
  });

  it("applies op batches in order and tracks the revision", () => {
    const state = fold([
      makeSnapshot([makeCell("a")]),
      {
        t: "ops",
        rev: 1,
        origin: "agent",
        actor: "t1",
        ack: null,
        ops: [
          { type: "cell.insert", index: 1, cell: makeCell("b") },
          { type: "cell.source", id: "b", source: "x = 1" },
        ],
      },
    ]);
    expect(state.rev).toBe(1);
    expect(state.cells.map((cell) => [cell.id, cell.source, cell.rev])).toEqual([
      ["a", "", 0],
      ["b", "x = 1", 1],
    ]);
  });

  it("takes the server's cells on a reject", () => {
    const state = fold([
      makeSnapshot([makeCell("a", { source: "mine" }), makeCell("b")]),
      { t: "reject", id: "op1", reason: "stale", cells: [makeCell("a", { source: "theirs", rev: 3 })] },
    ]);
    expect(state.cells.map((cell) => cell.source)).toEqual(["theirs", ""]);
    expect(state.cells[0]!.rev).toBe(3);
  });

  it("folds a streamed turn: text, thinking, tool calls, then the final turn", () => {
    const call = { id: "k1", name: "read_cell", input: { cell: "a" }, status: "run" as const, summary: "", cell: "a" };
    const state = fold([
      makeSnapshot([]),
      { t: "agent.turn", turn: makeTurn("t1") },
      { t: "agent.delta", turn: "t1", field: "thinking", text: "hm" },
      { t: "agent.delta", turn: "t1", field: "answer", text: "The lr " },
      { t: "agent.tool", turn: "t1", call },
      { t: "agent.delta", turn: "t1", field: "answer", text: "is 0." },
      { t: "agent.tool", turn: "t1", call: { ...call, status: "done", summary: "5 lines" } },
    ]);
    const turn = state.turns[0]!;
    expect([turn.answer, turn.thinking]).toEqual(["The lr is 0.", "hm"]);
    expect(turn.tools).toEqual([{ ...call, status: "done", summary: "5 lines" }]);

    const done = reduce(state, { t: "agent.turn", turn: makeTurn("t1", { status: "done", answer: "final" }) });
    expect(done.turns).toHaveLength(1);
    expect(done.turns[0]!.answer).toBe("final");
    expect(() => reduce(state, { t: "agent.delta", turn: "nope", field: "answer", text: "x" })).toThrow(SyncError);
  });

  it("replaces the timeline on a new session and drops the reports of the turns that left", () => {
    const report = (turn: string): ContextReport => ({ turn, mode: "full", sections: [], tokens: 10, budget: 100 });
    const state = fold([
      makeSnapshot([]),
      { t: "agent.turn", turn: makeTurn("t1") },
      { t: "agent.turn", turn: makeTurn("t2") },
      { t: "context.report", report: report("t1") },
      { t: "context.report", report: report("t2") },
      { t: "agent.turns", turns: [makeTurn("t2")] },
    ]);
    expect(state.turns.map((turn) => turn.id)).toEqual(["t2"]);
    expect(Object.keys(state.reports)).toEqual(["t2"]);
  });

  it("keeps context reports across a reconnect to the same notebook only", () => {
    const report: ContextReport = { turn: "t1", mode: "full", sections: [], tokens: 10, budget: 100 };
    const state = fold([makeSnapshot([]), { t: "context.report", report }]);
    expect(reduce(state, makeSnapshot([])).reports).toEqual({ t1: report });
    expect(reduce(state, makeSnapshot([], { path: "other.ipynb" })).reports).toEqual({});
  });

  it("finds the latest turn of each agent cell", () => {
    const turns = [makeTurn("t1", { cell: "a" }), makeTurn("t2"), makeTurn("t3", { cell: "a" })];
    expect(turnsByCell(turns).get("a")!.id).toBe("t3");
    expect(turnsByCell(turns).size).toBe(1);
  });
});
