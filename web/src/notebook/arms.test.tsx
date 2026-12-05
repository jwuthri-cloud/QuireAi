/** Blocks of arms: how the flat cell list is laid out, how the commands move through it, how it renders. */

import { renderToString } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { type CommandContext, execute } from "../commands/commands";
import type { ArmsBlock, Cell, ClientMessage, ServerMessage } from "../protocol/types";
import { NotebookClient, type SocketLike } from "../sync/client";
import { type NotebookState, reduce } from "../sync/reducer";
import { ClientProvider } from "../sync/store";
import { RUNTIME, makeCell, makeSnapshot, makeTurn } from "../sync/testing";
import { Notebook } from "./Notebook";
import { type Tabs, armStart, home, isBlock, mainCells, positions, rows, visibleCells } from "./arms";
import { INITIAL_UI, type UiActions, UiActionsContext, type UiState, reduceUi } from "./ui";

const BLOCK: ArmsBlock = {
  id: "g1",
  goal: "double the rows",
  origin: "ask",
  arms: [
    { id: "a", title: "loop", instruction: "use a for loop", status: "done", verdict: "A loop gives **[6, 2, 4]**.", leaked: [] },
    { id: "b", title: "map", instruction: "use map", status: "running", verdict: "", leaked: ["rows"] },
  ],
};

function member(id: string, arm: string, extra: Partial<Cell> = {}): Cell {
  return makeCell(id, { metadata: { quire: { arm: { group: "g1", id: arm } } }, ...extra });
}

function cells(): Cell[] {
  return [
    makeCell("load", { source: "rows = [3, 1, 2]" }),
    makeCell("ask", { kind: "agent", source: "try 2 ways to double the rows" }),
    makeCell("head", { kind: "markdown", source: "**✦ Arms** — double the rows", metadata: { quire: { arms: BLOCK } } }),
    member("a1", "a", { source: "doubled = [row * 2 for row in rows]" }),
    member("a2", "a", { source: "doubled", execution_count: 4 }),
    member("b1", "b", { source: "list(map(double, rows))" }),
    makeCell("tail", { source: "len(rows)" }),
  ];
}

const ids = (list: readonly { id: string }[]) => list.map((item) => item.id);

describe("layout of a block of arms", () => {
  it("is one row with the cells of each arm", () => {
    const layout = rows(cells());
    expect(layout.map((row) => (isBlock(row) ? `block ${row.index}-${row.end}` : row.cell.id))).toEqual([
      "load",
      "ask",
      "block 2-6",
      "tail",
    ]);
    const block = layout.find(isBlock)!;
    expect([ids(block.cells.a!), ids(block.cells.b!)]).toEqual([["a1", "a2"], ["b1"]]);
    expect([armStart(block, "a"), armStart(block, "b")]).toEqual([3, 5]);
  });

  it("shows the cells of the open arm only, and counts a block as one cell", () => {
    expect(ids(visibleCells(cells(), {}))).toEqual(["load", "ask", "head", "a1", "a2", "tail"]);
    expect(ids(visibleCells(cells(), { g1: "b" }))).toEqual(["load", "ask", "head", "b1", "tail"]);
    expect(ids(visibleCells(cells(), { g1: "gone" }))).toContain("a1"); // an unknown tab: the first arm
    expect(ids(mainCells(cells()))).toEqual(["load", "ask", "head", "tail"]);
    // An arm's cells are numbered as they will be once that arm is kept.
    expect(Object.fromEntries(positions(cells()))).toEqual({ load: 1, ask: 2, head: 3, a1: 3, a2: 4, b1: 3, tail: 4 });
  });
});

class FakeSocket implements SocketLike {
  sent: ClientMessage[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((data: unknown) => void) | null = null;
  onclose: (() => void) | null = null;
  send(data: string): void {
    this.sent.push(JSON.parse(data) as ClientMessage);
  }
  close(): void {}
}

/**
 * Runs commands one after the other, each with one cell selected.
 * Returns what the last one sent to the server, and what got selected.
 */
async function commands(steps: [id: string, selected: string][], tabs: Tabs = {}) {
  let socket!: FakeSocket;
  const client = new NotebookClient("ws://test/ws", () => (socket = new FakeSocket()));
  client.start();
  socket.onopen?.();
  socket.onmessage?.(JSON.stringify(makeSnapshot(cells()) satisfies ServerMessage));
  const picked: string[] = [];
  const actions = { select: (cell: string) => picked.push(cell), edit: (cell: string) => picked.push(cell), leaveEdit() {} };
  let before = 0;
  for (const [id, selected] of steps) {
    before = socket.sent.length;
    const ctx = {
      client,
      state: client.getView().state!,
      ui: { ...INITIAL_UI, selected, tabs },
      actions: actions as unknown as UiActions,
    } as CommandContext;
    execute(id, ctx);
    await new Promise((done) => setTimeout(done, 0)); // `run` waits for unsent text first
  }
  const sent = socket.sent.slice(before);
  const ops = sent.flatMap((message) => (message.t === "op" ? message.ops : []));
  return { sent, ops, picked };
}

const command = (id: string, selected: string, tabs: Tabs = {}) => commands([[id, selected]], tabs);

describe("commands around a block of arms", () => {
  it("step through the cells that are on the page", async () => {
    expect((await command("select.next", "ask")).picked).toEqual(["head"]);
    expect((await command("select.next", "head")).picked).toEqual(["a1"]);
    expect((await command("select.next", "a2")).picked).toEqual(["tail"]);
    expect((await command("select.next", "head", { g1: "b" })).picked).toEqual(["b1"]);
    expect((await command("select.prev", "tail", { g1: "b" })).picked).toEqual(["b1"]);
  });

  it("add a cell to the arm it is added in, and around the whole block otherwise", async () => {
    const inArm = (await command("cell.insert-below", "a2")).ops[0];
    expect(inArm).toMatchObject({ type: "cell.insert", index: 5, cell: { metadata: { quire: { arm: { group: "g1", id: "a" } } } } });
    expect((await command("cell.insert-above", "a1")).ops[0]).toMatchObject({ index: 3, cell: { metadata: { quire: {} } } });
    expect((await command("cell.insert-below", "head")).ops[0]).toMatchObject({ index: 6, cell: { metadata: {} } });
    expect((await command("cell.insert-above", "head")).ops[0]).toMatchObject({ index: 2, cell: { metadata: {} } });
    // A question for Claude cannot be in an arm: it goes below the block.
    expect((await command("cell.ask-below", "a1")).ops[0]).toMatchObject({ index: 6, cell: { kind: "agent", metadata: {} } });
  });

  it("move a cell inside its arm, and any other cell past the whole block", async () => {
    expect((await command("cell.move-down", "a1")).ops).toEqual([{ type: "cell.move", id: "a1", index: 4 }]);
    expect((await command("cell.move-down", "a2")).ops).toEqual([]); // the next cell is another arm's
    expect((await command("cell.move-up", "a1")).ops).toEqual([]);
    expect((await command("cell.move-down", "ask")).ops).toEqual([{ type: "cell.move", id: "ask", index: 5 }]);
    expect((await command("cell.move-up", "tail")).ops).toEqual([{ type: "cell.move", id: "tail", index: 2 }]);
    expect((await command("cell.move-up", "head")).ops).toEqual([]);
  });

  it("paste a cell into the arm it is pasted in, and as a plain cell anywhere else", async () => {
    const intoArm = (await commands([["cell.copy", "load"], ["cell.paste", "a2"]])).ops;
    expect(intoArm).toMatchObject([{ type: "cell.insert", index: 5, cell: { source: "rows = [3, 1, 2]" } }]);
    expect(intoArm[0]).toMatchObject({ cell: { metadata: { quire: { arm: { group: "g1", id: "a" } } } } });
    const outOfArm = (await commands([["cell.copy", "a1"], ["cell.paste", "tail"]])).ops[0];
    expect(outOfArm).toMatchObject({ type: "cell.insert", index: 7, cell: { metadata: {} } });
    expect(outOfArm).not.toHaveProperty("cell.metadata.quire");
    const otherArm = (await commands([["cell.copy", "a1"], ["cell.paste", "b1"]], { g1: "b" })).ops[0];
    expect(otherArm).toMatchObject({ index: 6, cell: { metadata: { quire: { arm: { group: "g1", id: "b" } } } } });
    const onBlock = (await commands([["cell.copy", "load"], ["cell.paste", "head"]])).ops[0];
    expect(onBlock).toMatchObject({ index: 6 });
    expect(onBlock).not.toHaveProperty("cell.metadata.quire");
    // A question for Claude cannot be in an arm: it goes below the block.
    const question = (await commands([["cell.copy", "ask"], ["cell.paste", "a1"]])).ops[0];
    expect(question).toMatchObject({ index: 6, cell: { kind: "agent" } });
    expect(question).not.toHaveProperty("cell.metadata.quire");
  });

  it("put a deleted cell back in its arm, and never put another cell into a block", async () => {
    const back = (await commands([["cell.delete", "a2"], ["cell.undo-delete", "tail"]])).ops;
    expect(back).toMatchObject([{ type: "cell.insert", index: 4, cell: { id: "a2", metadata: { quire: { arm: { id: "a" } } } } }]);
    const cut = (await commands([["cell.cut", "a1"], ["cell.undo-delete", "load"]])).ops;
    expect(cut).toMatchObject([{ type: "cell.insert", index: 3, cell: { id: "a1" } }]);
    // The arm went away meanwhile (kept or discarded): the cell comes back as a plain cell.
    const plain = home([makeCell("load"), makeCell("tail")], member("a2", "a"), 4);
    expect(plain).toMatchObject({ index: 2, cell: { id: "a2", metadata: {} } });
    // A block came meanwhile where a plain cell was: the cell goes below the block.
    expect(home(cells(), makeCell("old"), 4)).toMatchObject({ index: 6, cell: { id: "old" } });
    expect(home(cells(), makeCell("old"), 2)).toMatchObject({ index: 2 });
  });

  it("leave the block itself alone, and leave the arms out of a run of the notebook", async () => {
    for (const id of ["cell.delete", "cell.cut", "cell.copy", "cell.clear-outputs", "cell.to-code", "cell.hide", "cell.edit"]) {
      expect((await command(id, "head")).sent).toEqual([]);
    }
    expect((await command("notebook.run-all", "load")).sent).toEqual([{ t: "exec", cells: ["load", "tail"] }]);
    const atEnd = await command("cell.run-advance", "a2");
    expect(atEnd.sent[0]).toMatchObject({ t: "op", ops: [{ type: "cell.insert", index: 5 }] }); // a new cell of arm A
    expect(atEnd.ops[0]).toMatchObject({ cell: { metadata: { quire: { arm: { id: "a" } } } } });
    expect(atEnd.sent[1]).toEqual({ t: "exec", cells: ["a2"] });
  });
});

describe("a block made by hand", () => {
  it("is asked of the server below the selected cell, or at the end", async () => {
    const below = (await command("cell.arms-below", "load")).sent;
    expect(below).toMatchObject([{ t: "arms", action: "new", cell: "load" }]);
    expect((below[0] as { group: string }).group).toMatch(/^[0-9a-f]{8}$/);
    expect((await command("cell.arms-below", "")).sent).toMatchObject([{ t: "arms", action: "new", cell: null }]);
  });

  it("has no agent's brief, state or verdict, and can get more arms up to four", () => {
    const manual: ArmsBlock = {
      id: "g1",
      goal: "New arms",
      origin: null,
      arms: ["a", "b"].map((id) => ({ id, title: `Arm ${id.toUpperCase()}`, instruction: "", status: "done", verdict: "", leaked: [] })),
    };
    const head = makeCell("head", { kind: "markdown", metadata: { quire: { arms: manual } } });
    const html = render(reduce(null, makeSnapshot([head, member("a1", "a"), member("b1", "b")], { runtime: { ...RUNTIME, arms: ["g1/a", "g1/b"] } })));
    expect(html).toContain("New arms");
    expect(html).toContain("+ Arm");
    expect(html).toContain("Keep this arm");
    expect(html).toContain(">1 cell<");
    expect(html).not.toContain("done");
    expect(html).not.toContain("arms-task");
    expect(html).not.toContain("dot");
    const full = { ...manual, arms: ["a", "b", "c", "d"].map((id) => ({ ...manual.arms[0]!, id })) };
    expect(render(reduce(null, makeSnapshot([{ ...head, metadata: { quire: { arms: full } } }])))).not.toContain("+ Arm");
  });
});

describe("the work of an arm", () => {
  const work = makeTurn("w1", { arm: { group: "g1", id: "a" }, prompt: "use a for loop" });

  it("is kept apart from the chat", () => {
    let state = reduce(null, makeSnapshot(cells(), { turns: [makeTurn("chat")], arm_turns: [] }));
    state = reduce(state, { t: "agent.turn", turn: work });
    state = reduce(state, { t: "agent.delta", turn: "w1", field: "answer", text: "A loop" });
    state = reduce(state, { t: "agent.tool", turn: "w1", call: { id: "k", name: "run_cell", input: {}, status: "run", summary: "", cell: "a1" } });
    expect(ids(state.turns)).toEqual(["chat"]);
    expect(state.arm_turns).toMatchObject([{ id: "w1", answer: "A loop", tools: [{ id: "k" }] }]);
    state = reduce(state, { t: "agent.turns", turns: [] }); // another chat is opened: the arms go on
    expect(ids(state.arm_turns)).toEqual(["w1"]);
  });

  it("opens the tab that the user picks", () => {
    expect(reduceUi(INITIAL_UI, { type: "tab", group: "g1", arm: "b" }).tabs).toEqual({ g1: "b" });
  });
});

const ACTIONS: UiActions = {
  select() {},
  edit() {},
  leaveEdit() {},
  blurred() {},
  inspect() {},
  setPalette() {},
  setPromptEditor() {},
  showTab() {},
  run() {},
};

function render(state: NotebookState, ui: UiState = INITIAL_UI): string {
  const client = new NotebookClient("ws://test/ws", () => {
    throw new Error("the render tests never connect");
  });
  const html = renderToString(
    <ClientProvider client={client}>
      <UiActionsContext value={ACTIONS}>
        <Notebook state={state} drafts={{}} ui={ui} mentions={() => ({ cells: [], variables: [] })} />
      </UiActionsContext>
    </ClientProvider>,
  );
  return html.replaceAll("<!-- -->", "");
}

describe("a block of arms on the page", () => {
  const working = reduce(
    null,
    makeSnapshot(cells(), {
      runtime: { ...RUNTIME, arms: ["g1/a", "g1/b"] },
      arm_turns: [
        makeTurn("w1", { arm: { group: "g1", id: "a" }, status: "done", seconds: 12, answer: "A loop gives **[6, 2, 4]**." }),
        makeTurn("w2", {
          arm: { group: "g1", id: "b" },
          tools: [{ id: "k", name: "run_cell", input: { cell: "b1" }, status: "run", summary: "", cell: "b1" }],
        }),
      ],
    }),
  );

  it("is one block with a tab per arm and the cells of the open arm", () => {
    const html = render(working);
    expect(html).toContain('role="tablist"');
    expect(html.match(/role="tab"/g)).toHaveLength(2);
    expect(html).toMatch(/aria-selected="true"[^>]*>.*?<span class="arms-letter">A<\/span><span[^>]*>loop/);
    expect(html).toContain("double the rows");
    expect(html).toContain("done in 12 s · 2 cells");
    expect(html).toContain("<strong>[6, 2, 4]</strong>"); // its verdict
    expect(html).toContain("Keep this arm");
    expect(html).toContain("Stop all"); // arm B is still working
    expect(html).toContain("Discard all");
    expect(html).toContain('data-cell="a1"');
    expect(html).not.toContain('data-cell="b1"'); // the other arm's cells are not on the page
    expect(html).not.toContain("<strong>✦ Arms</strong>"); // the header is the block, not a text cell
    expect(html).toContain('data-cell="tail"');
    // The block is cell 3 for `@`; the cells in a tab have the numbers they get when the arm is kept.
    expect(html.match(/class="cell-pos"[^>]*>[@#]\d+/g)?.map((mark) => mark.replace(/.*>/, ""))).toEqual(["@1", "@2", "@3", "#3", "#4", "@4"]);
  });

  it("shows a working arm with its trace, a way to stop it, and what it changed in place", () => {
    const html = render(working, { ...INITIAL_UI, tabs: { g1: "b" }, selected: "head" });
    expect(html).toContain('class="arms is-selected"');
    expect(html).toContain("working… · 1 cell");
    expect(html).toContain(">Stop</button>");
    expect(html).not.toContain("Keep this arm");
    expect(html).toContain("Changed in place in the main notebook: rows");
    expect(html).toContain("run_cell");
    expect(html).toContain('data-cell="b1"');
    expect(html).not.toContain('data-cell="a1"');
  });

  it("still shows the verdicts after a restart, and says that the variables are gone", () => {
    const html = render(reduce(null, makeSnapshot(cells())));
    expect(html).toContain("<strong>[6, 2, 4]</strong>");
    expect(html).toContain("variables are gone");
    expect(html).not.toContain("Stop all");
    expect(render(reduce(null, makeSnapshot(cells())), { ...INITIAL_UI, tabs: { g1: "b" } })).toContain("stopped · 1 cell");
  });
});
