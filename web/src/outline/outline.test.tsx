/** The outline and the folds: what a heading is, which cells a fold hides, how the commands and the page follow. */

import { renderToString } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { COMMANDS, type CommandContext, execute } from "../commands/commands";
import { Notebook } from "../notebook/Notebook";
import { Toolbar } from "../notebook/Toolbar";
import { commandKey, globalKey } from "../notebook/keyboard";
import { INITIAL_UI, type UiActions, UiActionsContext, type UiState } from "../notebook/ui";
import type { ArmsBlock, Cell, ClientMessage, Output, ServerMessage, Snapshot } from "../protocol/types";
import type { SidebarView } from "../shell/workspace";
import { NotebookClient, type SocketLike } from "../sync/client";
import { applyOp, flagsOf } from "../sync/ops";
import { reduce } from "../sync/reducer";
import { ClientProvider } from "../sync/store";
import { makeCell, makeSnapshot, makeTurn } from "../sync/testing";
import { Outline } from "./Outline";
import { cellsOnPage, folds, headingsOf, outline, selectionKeeper } from "./sections";

const text = (id: string, source: string, folded = false): Cell =>
  makeCell(id, { kind: "markdown", source, metadata: folded ? { quire: { folded: true } } : {} });

/** A notebook of two chapters; `folded` names the heading cells whose section is folded. */
function cells(...folded: string[]): Cell[] {
  const heading = (id: string, source: string) => text(id, source, folded.includes(id));
  return [
    makeCell("intro", { source: "import pandas as pd" }),
    heading("data", "# Data"),
    makeCell("load", { source: "df = load()" }),
    heading("clean", "## Clean\n\nDrop the empty rows."),
    makeCell("drop", { source: "df = df.dropna()" }),
    makeCell("ask", { kind: "agent", source: "# why are rows empty?" }),
    heading("detail", "### Details"),
    makeCell("count", { source: "len(df)" }),
    heading("plot", "## Plot"),
    makeCell("draw", { source: "df.plot()" }),
    heading("results", "# Results"),
    makeCell("end", { source: "df.describe()" }),
  ];
}

const BLOCK: ArmsBlock = {
  id: "g1",
  goal: "two ways",
  origin: null,
  arms: [
    { id: "a", title: "loop", instruction: "use a loop", status: "done", verdict: "", leaked: [] },
    { id: "b", title: "map", instruction: "use map", status: "done", verdict: "", leaked: [] },
  ],
};

/** A section that holds a block of arms; the block's own cells start with a `#` too. */
function withArms(folded = false): Cell[] {
  const member = (id: string, arm: string, extra: Partial<Cell> = {}) =>
    makeCell(id, { metadata: { quire: { arm: { group: "g1", id: arm } } }, ...extra });
  return [
    text("top", "# Try", folded),
    makeCell("head", { kind: "markdown", source: "# ✦ Arms", metadata: { quire: { arms: BLOCK } } }),
    member("a1", "a", { kind: "markdown", source: "# In arm A" }),
    member("b1", "b"),
    makeCell("tail"),
    text("next", "# Next"),
  ];
}

const ids = (list: readonly { id: string }[]) => list.map((item) => item.id);

describe("the headings of a text", () => {
  it("are the lines that start with one to three #, and nothing deeper", () => {
    const { headings } = headingsOf("# One\n\nwords # not one\n## Two\n### Three\n#### Four\n#NoSpace\n    # code by indent\n#");
    expect(headings).toEqual([
      { level: 1, text: "One" },
      { level: 2, text: "Two" },
      { level: 3, text: "Three" },
    ]);
  });

  it("are not looked for in fenced code", () => {
    const fenced = "```python\n# a comment\n```\n## After\n~~~\n# tilde\n```\n# still tilde\n~~~\n````\n```\n# a fence in a fence\n````\n# Out";
    expect(headingsOf(fenced).headings.map((heading) => heading.text)).toEqual(["After", "Out"]);
    expect(headingsOf("```\n# never closed").headings).toEqual([]);
    expect(headingsOf("``` code in a line ```\n# Seen").headings).toEqual([{ level: 1, text: "Seen" }]);
  });

  it("are read as plain words", () => {
    expect(headingsOf("## **Bold** and `code` in [a link](http://x.io) ##").headings[0]!.text).toBe("Bold and code in a link");
    expect(headingsOf("# load_data, step 2\r\n## Next\r\n").headings.map((heading) => heading.text)).toEqual(["load_data, step 2", "Next"]);
  });

  it("tell whether the text starts with one", () => {
    expect(headingsOf("\n\n## Start\nwords").lead).toBe(2);
    expect(headingsOf("words\n# Later")).toEqual({ headings: [{ level: 1, text: "Later" }], lead: null });
    expect(headingsOf("```\nx = 1\n```\n# After code").lead).toBeNull();
    expect(headingsOf("").lead).toBeNull();
  });
});

describe("the outline", () => {
  const lines = (list: readonly Cell[], selected: string | null = null) =>
    outline(list, selected).map((entry) => `${"  ".repeat(entry.depth)}${entry.text}`);

  it("lists the headings of the text cells in notebook order, as a tree", () => {
    expect(lines(cells())).toEqual(["Data", "  Clean", "    Details", "  Plot", "Results"]);
    expect(outline(cells(), null).map((entry) => entry.cell)).toEqual(["data", "clean", "detail", "plot", "results"]);
  });

  it("puts a heading under the nearest heading of a higher level, also when a level is left out", () => {
    const skipped = [text("a", "## A"), text("b", "### B\n\n### B2"), text("c", "# C"), text("d", "### D")];
    expect(lines(skipped)).toEqual(["A", "  B", "  B2", "C", "  D"]);
    expect(new Set(outline(skipped, null).map((entry) => entry.key)).size).toBe(5);
  });

  it("leaves out code cells, raw cells, questions for Claude and the blocks of arms", () => {
    const mixed = [...withArms(), makeCell("code", { source: "# a comment" }), makeCell("raw", { kind: "raw", source: "# raw" })];
    expect(lines([...cells(), ...mixed])).toEqual(["Data", "  Clean", "    Details", "  Plot", "Results", "Try", "Next"]);
    expect(outline([], null)).toEqual([]);
  });

  it("marks the section that holds the selected cell", () => {
    const current = (selected: string | null, list = cells()) =>
      outline(list, selected)
        .filter((entry) => entry.current)
        .map((entry) => entry.text);
    expect(current("drop")).toEqual(["Clean"]);
    expect(current("count")).toEqual(["Details"]);
    expect(current("clean")).toEqual(["Clean"]); // a heading cell: its own section
    expect(current("intro")).toEqual([]); // above the first heading
    expect(current(null)).toEqual([]);
    expect(current("b1", withArms())).toEqual(["Try"]); // a cell of an arm: the section its block is in
    expect(current("two", [text("one", "# One"), text("two", "## Two\n\n## Three")])).toEqual(["Two"]);
  });

  it("shows which sections are folded, and which headings a fold takes off the page", () => {
    const entries = outline(cells("clean", "results"), null);
    expect(entries.filter((entry) => entry.folded).map((entry) => entry.text)).toEqual(["Clean", "Results"]);
    expect(entries.filter((entry) => entry.away).map((entry) => entry.text)).toEqual(["Details"]);
  });
});

describe("a folded section", () => {
  const hidden = (list: readonly Cell[]) => [...folds(list).under.keys()];

  it("hides every cell after its heading, up to the next heading of the same or a higher level", () => {
    expect(hidden(cells())).toEqual([]);
    expect(hidden(cells("clean"))).toEqual(["drop", "ask", "detail", "count"]);
    expect(hidden(cells("detail"))).toEqual(["count"]);
    expect(hidden(cells("data"))).toEqual(["load", "clean", "drop", "ask", "detail", "count", "plot", "draw"]);
    expect(hidden(cells("results"))).toEqual(["end"]); // the last section: to the end of the notebook
  });

  it("folds the sections inside it with it, and they stay folded when it opens", () => {
    const { under } = folds(cells("data", "detail"));
    expect(under.get("count")).toEqual(["data", "detail"]); // the outermost first
    expect(under.get("detail")).toEqual(["data"]);
    expect(hidden(cells("detail", "plot"))).toEqual(["count", "draw"]);
  });

  it("counts the cells of each section", () => {
    expect(Object.fromEntries(folds(cells()).sections)).toEqual({ data: 8, clean: 4, detail: 1, plot: 1, results: 1 });
  });

  it("ends at a heading in the middle of a cell, and such a cell starts no section", () => {
    const list = [text("a", "## A", true), makeCell("x"), text("mid", "Words first.\n\n## B", true), makeCell("y")];
    expect(hidden(list)).toEqual(["x"]);
    expect([...folds(list).sections.keys()]).toEqual(["a"]);
  });

  it("has the level of the heading its cell starts with", () => {
    const list = [text("a", "# A\n\n## A2", true), makeCell("x"), text("b", "## B"), makeCell("y"), text("c", "# C")];
    expect(hidden(list)).toEqual(["x", "b", "y"]);
  });

  it("is not made by the flag on a cell that starts no section", () => {
    const flagged = { metadata: { quire: { folded: true } } };
    const list = [makeCell("code", { source: "# comment", ...flagged }), makeCell("x"), text("deep", "#### Deep", true), makeCell("y")];
    expect(hidden(list)).toEqual([]);
  });

  it("hides a block of arms as a whole, and counts it as one cell", () => {
    expect(hidden(withArms(true))).toEqual(["head", "a1", "b1", "tail"]);
    expect(folds(withArms()).sections.get("top")).toBe(2);
    // The cells of an arm start no section and end none.
    expect([...folds(withArms()).sections.keys()]).toEqual(["top", "next"]);
  });

  it("takes its cells off the page, not out of the notebook", () => {
    const tabs = { g1: "b" };
    expect(ids(cellsOnPage(cells("clean"), {}))).toEqual(["intro", "data", "load", "clean", "plot", "draw", "results", "end"]);
    expect(ids(cellsOnPage(withArms(), tabs))).toEqual(["top", "head", "b1", "tail", "next"]);
    expect(ids(cellsOnPage(withArms(true), tabs))).toEqual(["top", "next"]);
  });

  it("is a flag in the notebook file, set and removed by the op that sets any flag", () => {
    const on = applyOp(cells(), { type: "cell.meta", id: "clean", patch: { folded: true } });
    expect(on[3]!.metadata).toEqual({ quire: { folded: true } });
    expect(flagsOf(on[3]!).folded).toBe(true);
    expect(applyOp(on, { type: "cell.meta", id: "clean", patch: { folded: null } })[3]!.metadata).toEqual({});
  });
});

describe("the selection and a fold", () => {
  /** The cells with one more, right after the cell `after`. */
  const added = (list: Cell[], after: string, cell: Cell) => list.toSpliced(list.findIndex((item) => item.id === after) + 1, 0, cell);

  it("stays where it is while its cell is on the page", () => {
    const keep = selectionKeeper();
    expect(keep(cells("clean"), "load", false)).toBeNull();
    expect(keep(cells("clean"), "clean", false)).toBeNull(); // the heading of a folded section is on the page
    expect(keep(cells("clean"), "not-echoed-yet", false)).toBeNull();
  });

  it("goes to the heading when a fold closes over the selected cell", () => {
    const keep = selectionKeeper();
    expect(keep(cells(), "count", false)).toBeNull();
    expect(keep(cells("data"), "count", false)).toEqual({ select: "data" });
    expect(keep(cells("data"), "count", false)).toEqual({ select: "data" }); // the same answer until the selection moves
    expect(keep(cells("data"), "data", false)).toBeNull();
  });

  it("opens every fold over a cell it arrives on, and asks for each once", () => {
    const keep = selectionKeeper();
    expect(keep(cells("data", "detail", "plot"), "intro", false)).toBeNull();
    expect(keep(cells("data", "detail", "plot"), "count", false)).toEqual({ unfold: ["data", "detail"] });
    expect(keep(cells("detail", "plot"), "count", false)).toBeNull(); // the first answer came, the second is on its way
    expect(keep(cells("plot"), "count", false)).toBeNull();
    expect(keep(cells("plot"), "draw", false)).toEqual({ unfold: ["plot"] });
  });

  it("opens the fold that a new cell lands under, also when the cell is edited at once", () => {
    for (const editing of [false, true]) {
      const keep = selectionKeeper();
      expect(keep(cells("clean"), "clean", false)).toBeNull();
      expect(keep(cells("clean"), "new", editing)).toBeNull(); // selected at once, in the notebook a moment later
      expect(keep(added(cells("clean"), "clean", makeCell("new")), "new", editing)).toEqual({ unfold: ["clean"] });
    }
  });

  it("waits for the text of a cell that is being typed, then looks at what it became", () => {
    const retyped = (source: string) => cells("clean").map((cell) => (cell.id === "plot" ? { ...cell, source } : cell));
    const keep = selectionKeeper();
    expect(keep(cells("clean"), "plot", true)).toBeNull();
    expect(keep(retyped("#"), "plot", true)).toBeNull(); // not a heading at this keystroke: under the fold above
    expect(keep(retyped("## Plots"), "plot", false)).toBeNull(); // a heading again: nothing to do
    expect(keep(retyped("Plots"), "plot", true)).toBeNull();
    expect(keep(retyped("Plots"), "plot", false)).toEqual({ unfold: ["clean"] }); // it is part of the folded section now
  });

  it("does not wait for a cell of an arm: it goes off the page with its block", () => {
    const keep = selectionKeeper();
    expect(keep(withArms(), "a1", true)).toBeNull();
    expect(keep(withArms(true), "a1", true)).toEqual({ select: "top" });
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

/** Runs one command with one cell selected. Returns what it sent (`sent` fills as it goes), what got selected, and the sidebar it asked for. */
function command(id: string, selected: string, list: Cell[], ui: Partial<UiState> = {}, sidebar: SidebarView | null = null) {
  let socket!: FakeSocket;
  const client = new NotebookClient("ws://test/ws", () => (socket = new FakeSocket()));
  client.start();
  socket.onopen?.();
  socket.onmessage?.(JSON.stringify(makeSnapshot(list) satisfies ServerMessage));
  const picked: string[] = [];
  const sidebars: (SidebarView | null)[] = [];
  const actions = { select: (cell: string) => picked.push(cell), edit: (cell: string) => picked.push(cell), leaveEdit() {} };
  const ctx = {
    client,
    state: client.getView().state!,
    ui: { ...INITIAL_UI, selected, ...ui },
    sidebar,
    actions: actions as unknown as UiActions,
    setSidebar: (view: SidebarView | null) => sidebars.push(view),
  } as unknown as CommandContext;
  execute(id, ctx);
  const ops = socket.sent.flatMap((message) => (message.t === "op" ? message.ops : []));
  return { sent: socket.sent, ops, picked, sidebars };
}

describe("commands of the outline and the folds", () => {
  it("collapse hides the outputs of a code cell that has some, and always opens a collapsed cell again", () => {
    const printed: Output[] = [{ output_type: "stream", name: "stdout", text: "1\n" }];
    const hide = { type: "cell.meta", id: "c", patch: { collapsed: true } };
    const show = { type: "cell.meta", id: "c", patch: { collapsed: null } };
    const closed = { metadata: { quire: { collapsed: true } } };
    expect(command("cell.collapse", "c", [makeCell("c", { outputs: printed })]).ops).toEqual([hide]);
    expect(command("cell.collapse", "c", [makeCell("c", { outputs: printed, ...closed })]).ops).toEqual([show]);
    expect(command("cell.collapse", "c", [makeCell("c")]).ops).toEqual([]); // no output: nothing to hide
    expect(command("cell.collapse", "c", [makeCell("c", closed)]).ops).toEqual([show]); // its outputs were cleared
    expect(command("cell.collapse", "c", [makeCell("c", { kind: "agent" })]).ops).toEqual([hide]);
    expect(command("cell.collapse", "c", [makeCell("c", { kind: "markdown" })]).ops).toEqual([]);
  });

  it("fold and unfold the section of the selected heading cell", () => {
    const fold = { type: "cell.meta", id: "clean", patch: { folded: true } };
    const unfold = { type: "cell.meta", id: "clean", patch: { folded: null } };
    expect(command("cell.fold", "clean", cells()).ops).toEqual([fold]);
    expect(command("cell.fold", "clean", cells("clean")).ops).toEqual([unfold]);
    expect(command("cell.fold-close", "clean", cells()).ops).toEqual([fold]);
    expect(command("cell.fold-close", "clean", cells("clean")).ops).toEqual([]); // folded already
    expect(command("cell.fold-open", "clean", cells("clean")).ops).toEqual([unfold]);
    expect(command("cell.fold-open", "clean", cells()).ops).toEqual([]);
  });

  it("leave a cell that starts no section alone", () => {
    for (const id of ["cell.fold", "cell.fold-close", "cell.fold-open"]) {
      expect(command(id, "load", cells()).ops).toEqual([]);
      expect(command(id, "ask", cells()).ops).toEqual([]);
      expect(command(id, "head", withArms()).ops).toEqual([]);
      expect(command(id, "a1", withArms()).ops).toEqual([]);
    }
  });

  it("step over the cells of a folded section", () => {
    expect(command("select.next", "clean", cells("clean")).picked).toEqual(["plot"]);
    expect(command("select.prev", "plot", cells("clean")).picked).toEqual(["clean"]);
    expect(command("select.next", "top", withArms(true)).picked).toEqual(["next"]);
    expect(command("cell.run-advance", "clean", cells("clean")).picked).toEqual(["plot"]);
    // A cell under a fold is selected only while its text is typed: it runs, and the selection stays on it.
    expect(command("cell.run-advance", "drop", cells("clean")).picked).toEqual([]);
  });

  it("still run the cells of a folded section with the whole notebook", async () => {
    const { sent } = command("notebook.run-all", "intro", cells("data"));
    await new Promise((done) => setTimeout(done, 0)); // `run` waits for unsent text first
    expect(sent).toEqual([{ t: "exec", cells: ["intro", "load", "drop", "count", "draw", "end"] }]);
  });

  it("show or hide the outline in the sidebar, which also shows the files", () => {
    expect(command("view.outline", "load", cells()).sidebars).toEqual(["outline"]);
    expect(command("view.outline", "load", cells(), {}, "outline").sidebars).toEqual([null]);
    expect(command("view.outline", "load", cells(), {}, "files").sidebars).toEqual(["outline"]);
    expect(command("view.files", "load", cells(), {}, "outline").sidebars).toEqual(["files"]);
    expect(command("view.files", "load", cells(), {}, "files").sidebars).toEqual([null]);
  });

  it("have their keys: left and right arrow in command mode, Cmd+Shift+O and Cmd+Shift+E everywhere", () => {
    const press = (key: string, held: { shift?: boolean; mod?: boolean } = {}) => ({
      key,
      shift: held.shift ?? false,
      mod: held.mod ?? false,
      alt: false,
      selection: false,
    });
    const produced = [
      commandKey(press("ArrowLeft"), null).command,
      commandKey(press("ArrowRight"), null).command,
      globalKey(press("O", { mod: true, shift: true })),
      globalKey(press("E", { mod: true, shift: true })),
    ];
    expect(produced).toEqual(["cell.fold-close", "cell.fold-open", "view.outline", "view.files"]);
    expect(globalKey(press("e", { mod: true }))).toBeNull(); // Cmd+E stays the browser's
    const known = new Set(COMMANDS.map((entry) => entry.id));
    expect([...produced, "cell.fold"].every((id) => id !== null && known.has(id))).toBe(true);
    expect(globalKey(press("o", { mod: true }))).toBeNull(); // Cmd+O stays the browser's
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

interface Scene {
  ui?: Partial<UiState>;
  sidebar?: SidebarView | null;
  /** Text typed in a cell that the server does not hold yet, by cell id. */
  drafts?: Record<string, string>;
  /** The turns of the chat and of the arms. */
  work?: Partial<Snapshot>;
}

function render(what: "notebook" | "outline" | "toolbar", list: Cell[], { ui, sidebar = null, drafts = {}, work }: Scene = {}): string {
  const client = new NotebookClient("ws://test/ws", () => {
    throw new Error("the render tests never connect");
  });
  const state = reduce(null, makeSnapshot(list, work));
  const view = { ...INITIAL_UI, ...ui };
  const html = renderToString(
    <ClientProvider client={client}>
      <UiActionsContext value={ACTIONS}>
        {what === "notebook" && <Notebook state={state} drafts={drafts} ui={view} mentions={() => ({ cells: [], variables: [] })} />}
        {what === "outline" && <Outline cells={state.cells} selected={view.selected} />}
        {what === "toolbar" && <Toolbar state={state} ui={view} sidebar={sidebar} />}
      </UiActionsContext>
    </ClientProvider>,
  );
  // React marks the border between adjacent text nodes with an empty comment; the tests read text.
  return html.replaceAll("<!-- -->", "");
}

const shown = (html: string) => [...html.matchAll(/data-cell="([^"]+)"/g)].map((match) => match[1]);

describe("the page", () => {
  it("gives every heading cell a chevron, and no other cell", () => {
    const html = render("notebook", cells());
    expect(shown(html)).toHaveLength(12);
    expect(html.split('aria-label="Fold section"').length - 1).toBe(5);
    expect(html).not.toContain("cells folded");
  });

  it("leaves the cells of a folded section out, and says on the heading how many they are", () => {
    const html = render("notebook", cells("clean"));
    expect(shown(html)).toEqual(["intro", "data", "load", "clean", "plot", "draw", "results", "end"]);
    expect(html).toContain('aria-expanded="false" aria-label="Unfold section" title="Unfold section (→)"');
    expect(html).toMatch(/<button class="section-note"[^>]*>4 cells folded<\/button>/);
    expect(html).toContain("@9</span>"); // the cells after the fold keep their place: @ still counts the folded ones
    expect(render("notebook", cells("detail"))).toContain(">1 cell folded<");
  });

  it("folds a block of arms with its section", () => {
    expect(render("notebook", withArms())).toContain('class="arms"');
    const html = render("notebook", withArms(true));
    expect(html).not.toContain('class="arms"');
    expect(shown(html)).toEqual(["top", "next"]);
    expect(html).toContain("2 cells folded");
  });

  it("keeps a question and a block where Claude is at work in sight, also under a fold", () => {
    const asked = (status: "running" | "done") => ({ work: { turns: [makeTurn("t1", { cell: "ask", status })] } });
    expect(shown(render("notebook", cells("clean"), asked("running")))).toContain("ask");
    expect(shown(render("notebook", cells("clean"), asked("done")))).not.toContain("ask");
    const arm = (status: "queued" | "done") => ({ work: { arm_turns: [makeTurn("w1", { arm: { group: "g1", id: "a" }, status })] } });
    expect(render("notebook", withArms(true), arm("queued"))).toContain('class="arms"');
    expect(render("notebook", withArms(true), arm("done"))).not.toContain('class="arms"');
  });

  it("keeps a cell on the page while its text is typed, also under a fold", () => {
    // A heading that is being typed is not one at every keystroke: its cell must not go away under the hands.
    expect(shown(render("notebook", cells("clean"), { ui: { selected: "drop", mode: "edit" } }))).toContain("drop");
    expect(shown(render("notebook", cells("clean"), { ui: { selected: "drop" } }))).not.toContain("drop");
    expect(shown(render("notebook", cells("clean"), { drafts: { drop: "df = df.dropna(how='all')" } }))).toContain("drop");
  });

  it("shows the outline as a tree, with the selected cell's section and the folds marked", () => {
    const html = render("outline", cells("clean"), { ui: { selected: "load" } });
    expect(html).toContain('<nav class="outline" aria-label="Outline">');
    const entries = [...html.matchAll(/<button class="([^"]+)" style="--depth:(\d)"([^>]*)>(.*?)<\/button>/g)];
    expect(entries.map((entry) => `${entry[2]} ${/outline-text">([^<]*)</.exec(entry[4]!)![1]}`)).toEqual([
      "0 Data",
      "1 Clean",
      "2 Details",
      "1 Plot",
      "0 Results",
    ]);
    expect(entries.map((entry) => entry[3]!.includes('aria-current="location"'))).toEqual([true, false, false, false, false]);
    expect(entries.map((entry) => entry[4]!.includes('aria-label="Folded"'))).toEqual([false, true, false, false, false]);
    expect(entries.map((entry) => entry[1])).toEqual([
      "outline-entry",
      "outline-entry",
      "outline-entry is-away",
      "outline-entry",
      "outline-entry",
    ]);
  });

  it("says so in one line when there is no heading to list", () => {
    expect(render("outline", [])).toContain('<p class="outline-none">This notebook is empty.</p>');
    expect(render("outline", [makeCell("code"), text("words", "No heading here.")])).toContain("No headings in this notebook.");
  });

  it("has toolbar buttons for the outline and the files, pressed while shown", () => {
    const outline = 'aria-label="Show or hide the outline" aria-pressed="false" title="Show or hide the outline (⌘⇧O)"';
    const files = 'aria-label="Show or hide the files" aria-pressed="false" title="Show or hide the files (⌘⇧E)"';
    expect(render("toolbar", cells())).toContain(outline);
    expect(render("toolbar", cells())).toContain(files);
    expect(render("toolbar", cells(), { sidebar: "outline" })).toContain(outline.replace("false", "true"));
    expect(render("toolbar", cells(), { sidebar: "outline" })).toContain(files);
    expect(render("toolbar", cells(), { sidebar: "files" })).toContain(files.replace("false", "true"));
  });
});
