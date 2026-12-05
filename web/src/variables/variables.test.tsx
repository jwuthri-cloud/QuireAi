/** The Variables pane and the drawer it is a tab of: the pure logic, the messages, and what renders. */

import { renderToString } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { type CommandContext, commandById, execute } from "../commands/commands";
import { Drawer } from "../drawer/Drawer";
import { parseDrawer } from "../drawer/stored";
import { globalKey } from "../notebook/keyboard";
import { type DrawerTab, INITIAL_UI, type UiActions, UiActionsContext, reduceUi } from "../notebook/ui";
import type { VarsSummary } from "../protocol/table";
import type { ClientMessage, KernelInfo, Variable, VarsView } from "../protocol/types";
import { NotebookClient, type SocketLike } from "../sync/client";
import { type NotebookState, reduce } from "../sync/reducer";
import { ClientProvider } from "../sync/store";
import { RUNTIME, makeSnapshot } from "../sync/testing";
import { fitColumns } from "../lib/columns";
import { TABLE, drawing } from "./testing";
import { askFor, askOf, columnsLabel, emptyLine, filtered, pageLabel, sortClicked, stepped, variablesKey } from "./view";

function variable(name: string, extra: Partial<Variable> = {}): Variable {
  return { name, kind: "value", type: "int", shape: null, summary: "", cell: null, ...extra };
}

const FRAME = drawing({ pages: 20, page: 3, offset: 8, shown: 6, column_count: 24, table: { ...TABLE, sort: "age" } });
const IDLE: KernelInfo = { ...RUNTIME.kernel, state: "idle" };
const NOT_FILTERED = { filters: [], search: "" };

describe("what the pane asks for", () => {
  it("starts a variable at its first page and first columns, in its own order, not filtered", () => {
    expect(askFor("df")).toEqual({ name: "df", page: 0, offset: 0, sort: null, descending: false, ...NOT_FILTERED });
  });

  it("goes on from what a drawing shows: its page, its columns, and a frame's order and filter", () => {
    expect(askOf(FRAME)).toEqual({ name: "df", page: 3, offset: 8, sort: "age", descending: false, ...NOT_FILTERED });
    const narrowed = { ...TABLE, filters: [{ column: "age", op: "gt" as const, value: "30", value2: "" }], search: "Par" };
    expect(askOf(drawing({ table: narrowed }))).toMatchObject({ filters: narrowed.filters, search: "Par" });
    expect(askOf(drawing({ page: 2 }))).toEqual({ name: "df", page: 2, offset: 0, sort: null, descending: false, ...NOT_FILTERED });
  });

  it("steps through the pages, and stops at both ends", () => {
    expect(stepped(FRAME, "page.next")).toMatchObject({ page: 4, offset: 8, sort: "age" });
    expect(stepped(FRAME, "page.prev")).toMatchObject({ page: 2 });
    expect(stepped(drawing({ pages: 20, page: 19 }), "page.next")).toBeNull();
    expect(stepped(drawing({ pages: 20, page: 0 }), "page.prev")).toBeNull();
    expect(stepped(drawing(), "page.next")).toBeNull(); // one page: a short frame, or not a table at all
  });

  it("steps through the columns by as many as fit the pane", () => {
    expect(stepped(FRAME, "columns.next")).toMatchObject({ offset: 14, page: 3 });
    expect(stepped(FRAME, "columns.prev")).toMatchObject({ offset: 2 });
    expect(stepped({ ...FRAME, offset: 4 }, "columns.prev")).toMatchObject({ offset: 0 });
    expect(stepped({ ...FRAME, offset: 0 }, "columns.prev")).toBeNull();
    expect(stepped({ ...FRAME, offset: 18 }, "columns.next")).toBeNull(); // 18 + 6 = all 24
  });

  it("sorts by a click on a header: ascending, descending, then the frame's own order, from the first page", () => {
    const ask = askOf(FRAME);
    expect(sortClicked(ask, "name")).toEqual({ ...ask, page: 0, sort: "name", descending: false });
    expect(sortClicked(ask, "age")).toEqual({ ...ask, page: 0, sort: "age", descending: true });
    expect(sortClicked({ ...ask, descending: true }, "age")).toEqual({ ...ask, page: 0, sort: null, descending: false });
    expect(sortClicked({ ...ask, descending: true }, "name")).toMatchObject({ sort: "name", descending: false });
  });

  it("filters from the first page, and keeps the order and the columns", () => {
    const conditions = [{ column: "age", op: "between" as const, value: "20", value2: "30" }];
    expect(filtered(askOf(FRAME), conditions, "x")).toEqual({ ...askOf(FRAME), page: 0, filters: conditions, search: "x" });
  });

  it("counts the characters that fit the pane, within the limits of the protocol", () => {
    expect(fitColumns(800, 7.5)).toBe(106);
    expect(fitColumns(799.9, 8)).toBe(99); // a character that does not fit whole does not count
    expect(fitColumns(60, 8)).toBe(20);
    expect(fitColumns(9000, 6)).toBe(400);
    expect(fitColumns(0, 8)).toBeNull(); // the pane is not laid out yet
    expect(fitColumns(800, 0)).toBeNull(); // the font is not measured yet
    expect(fitColumns(800, Number.NaN)).toBeNull();
  });

  it("knows when the kernel's variables changed, whatever else the runtime says", () => {
    const before = [variable("df", { type: "DataFrame", shape: "3 x 2", summary: "columns a: int64" }), variable("n")];
    expect(variablesKey(before.map((entry) => ({ ...entry, cell: "c9" })))).toBe(variablesKey(before));
    expect(variablesKey([{ ...before[0]!, shape: "4 x 2" }, before[1]!])).not.toBe(variablesKey(before));
    expect(variablesKey([before[0]!, { ...before[1]!, summary: "7" }])).not.toBe(variablesKey(before));
    expect(variablesKey([before[0]!])).not.toBe(variablesKey(before));
  });

  it("says in one line why there is nothing to list", () => {
    expect(emptyLine(RUNTIME.kernel, 0)).toBe("No kernel is running. Run a cell to start one.");
    expect(emptyLine({ ...IDLE, state: "dead" }, 0)).toBe("No kernel is running. Run a cell to start one.");
    expect(emptyLine({ ...IDLE, state: "starting" }, 0)).toBe("The kernel is starting.");
    expect(emptyLine(IDLE, 0)).toBe("The kernel has no variables yet.");
    expect(emptyLine({ ...IDLE, state: "busy" }, 0)).toBe("The kernel has no variables yet.");
    expect(emptyLine(IDLE, 2)).toBeNull();
  });

  it("names the page and the columns on show", () => {
    expect(pageLabel(FRAME)).toBe("page 4 of 20");
    expect(columnsLabel(FRAME)).toBe("columns 9–14 of 24");
  });
});

describe("the drawer", () => {
  it("opens on the tab the browser kept, and on the terminal when it kept none", () => {
    expect(parseDrawer("shown", "variables")).toBe("variables");
    expect(parseDrawer("shown", "terminal")).toBe("terminal");
    expect(parseDrawer("shown", null)).toBe("terminal"); // kept before the drawer had tabs
    expect(parseDrawer("shown", "other")).toBe("terminal");
    expect(parseDrawer("hidden", "variables")).toBeNull();
    expect(parseDrawer(null, null)).toBeNull();
  });

  it("has a command and a key per tab: it opens the tab, and closes the drawer when the tab is on show", () => {
    expect(globalKey({ key: "I", shift: true, mod: true, alt: false, selection: false })).toBe("view.variables");
    expect(globalKey({ key: "i", shift: false, mod: true, alt: false, selection: false })).toBeNull();
    expect(commandById("view.variables")).toMatchObject({ title: "Show or hide the variables", keys: "⌘⇧I" });
    const run = (command: string, drawer: DrawerTab | null) => {
      const asked: (DrawerTab | null)[] = [];
      const ctx: Pick<CommandContext, "ui" | "setDrawer"> = {
        ui: { ...INITIAL_UI, drawer },
        setDrawer: (tab) => void asked.push(tab),
      };
      execute(command, ctx as CommandContext);
      return asked;
    };
    expect(run("view.variables", null)).toEqual(["variables"]);
    expect(run("view.variables", "terminal")).toEqual(["variables"]);
    expect(run("view.variables", "variables")).toEqual([null]);
    expect(run("view.terminal", null)).toEqual(["terminal"]);
    expect(run("view.terminal", "variables")).toEqual(["terminal"]);
    expect(run("view.terminal", "terminal")).toEqual([null]);
    expect(reduceUi(INITIAL_UI, { type: "drawer", tab: "variables" }).drawer).toBe("variables");
    expect(reduceUi({ ...INITIAL_UI, drawer: "variables" }, { type: "drawer", tab: null }).drawer).toBeNull();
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
  close(): void {
    this.onclose?.();
  }
}

describe("the messages", () => {
  it("numbers each request, and asks nothing while the server cannot be reached", () => {
    const socket = new FakeSocket();
    const client = new NotebookClient("ws://test/ws", () => socket);
    const ask = { ...askFor("df"), width: 96 };
    client.start();
    expect(client.viewVariable(ask)).toBeNull();
    socket.onopen?.();
    socket.onmessage?.(JSON.stringify(makeSnapshot([])));
    const first = client.viewVariable(ask);
    const conditions = [{ column: "age", op: "ge" as const, value: "30", value2: "" }];
    const second = client.viewVariable({ ...ask, page: 2, sort: "age", descending: true, filters: conditions, search: "Par" });
    const third = client.summariseColumn({ name: "df", column: "age", filters: conditions, search: "" });
    expect(second).toBeGreaterThan(first!);
    expect(third).toBeGreaterThan(second!);
    expect(socket.sent).toEqual([
      { t: "vars.view", id: first, name: "df", width: 96, page: 0, offset: 0, sort: null, descending: false, ...NOT_FILTERED },
      { t: "vars.view", id: second, name: "df", width: 96, page: 2, offset: 0, sort: "age", descending: true, filters: conditions, search: "Par" },
      { t: "vars.summary", id: third, name: "df", column: "age", filters: conditions, search: "" },
    ]);

    socket.onmessage?.(JSON.stringify(drawing({ id: second!, text: "drawn" })));
    expect(client.getView().state!.drawing).toMatchObject({ id: second, text: "drawn" });
    const summary: VarsSummary = { t: "vars.summary", id: third!, name: "df", column: "age", summary: null, error: "The kernel stopped." };
    socket.onmessage?.(JSON.stringify(summary));
    expect(client.getView().state!.summary).toEqual(summary);
    expect(client.getView().notices).toEqual([]);
    client.stop();
  });

  it("keeps the answer to the newest request, across a reconnect to the same notebook only", () => {
    let state = reduce(null, makeSnapshot([]));
    expect(state.drawing).toBeNull();
    state = reduce(state, drawing({ id: 5, text: "new" }));
    state = reduce(state, drawing({ id: 4, text: "old, but it arrived late" }));
    expect(state.drawing).toMatchObject({ id: 5, text: "new" });
    state = reduce(state, drawing({ id: 6, name: "other", error: "The kernel is busy." }));
    expect(state.drawing).toMatchObject({ id: 6, name: "other" });
    expect(reduce(state, makeSnapshot([])).drawing).toMatchObject({ id: 6 });
    expect(reduce(state, makeSnapshot([], { path: "other.ipynb" })).drawing).toBeNull();

    const summary = (id: number): VarsSummary => ({ t: "vars.summary", id, name: "df", column: "age", summary: null, error: `${id}` });
    state = reduce(reduce(state, summary(9)), summary(8));
    expect(state.summary).toMatchObject({ id: 9 });
    expect(reduce(state, makeSnapshot([])).summary).toMatchObject({ id: 9 });
    expect(reduce(state, makeSnapshot([], { path: "other.ipynb" })).summary).toBeNull();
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

function stateWith(variables: Variable[], shown: VarsView | null = null, kernel = IDLE): NotebookState {
  const state = reduce(null, makeSnapshot([], { runtime: { ...RUNTIME, kernel, variables } }));
  return shown === null ? state : reduce(state, shown);
}

/** The drawer on its Variables tab, as a string: there is no DOM in the test run. */
function render(state: NotebookState): string {
  const client = new NotebookClient("ws://test/ws", () => {
    throw new Error("the render tests never connect");
  });
  const html = renderToString(
    <ClientProvider client={client}>
      <UiActionsContext value={ACTIONS}>
        <Drawer path="nb.ipynb" state={state} tab="variables" />
      </UiActionsContext>
    </ClientProvider>,
  );
  return html.replaceAll("<!-- -->", "");
}

describe("VariablesPane", () => {
  const variables = [
    variable("df", { type: "DataFrame", shape: "1000 x 12", summary: "columns a: int64" }),
    variable("total", { kind: "function", type: "function", summary: "def total(values)" }),
  ];

  it("is a tab of the drawer, next to the terminal, which is not made before its tab is shown", () => {
    const html = render(stateWith(variables));
    expect(html).toMatch(/<button role="tab" aria-selected="false" title="Terminal \(⌘J\)">Terminal<\/button>/);
    expect(html).toMatch(/<button role="tab" aria-selected="true" title="Variables \(⌘⇧I\)">Variables<\/button>/);
    expect(html).toContain('<section class="vars" aria-label="Variables">');
    expect(html).not.toContain('class="terminal"');
  });

  it("shows one quiet line when there is no kernel, or no variable", () => {
    const off = render(stateWith([], null, RUNTIME.kernel));
    expect(off).toContain('<p class="vars-line" role="status">No kernel is running. Run a cell to start one.</p>');
    expect(off).not.toContain("vars-list");
    expect(render(stateWith([]))).toContain("The kernel has no variables yet.");
  });

  it("lists the kernel's variables with their type and their shape or length", () => {
    const html = render(stateWith(variables));
    expect(html).toContain("2 variables");
    expect(html).toMatch(
      /<button class="vars-item" aria-current="false" title="columns a: int64"><span class="name">df<\/span><span class="kind">DataFrame<\/span><span class="size">1000 x 12<\/span><\/button>/,
    );
    expect(html).toMatch(/<span class="name">total<\/span><span class="kind">function<\/span><span class="size"><\/span>/);
    expect(html).toContain("Choose a variable to look at it.");
  });

  it("shows the drawing of a variable that is not a frame in the theme's colours, with the controls it needs", () => {
    const text = "\u001b[1marr\u001b[0m\u001b[36m  ndarray\u001b[0m\n\u001b[90m╭──╮\u001b[0m";
    const array = variable("arr", { type: "ndarray", shape: "60 x 50" });
    const html = render(stateWith([...variables, array], drawing({ name: "arr", pages: 20, page: 3, offset: 8, shown: 6, column_count: 24, text })));
    expect(html).toMatch(/aria-current="true"[^>]*><span class="name">arr</);
    expect(html).toContain('<span style="color:var(--ansi-cyan)">  ndarray</span>');
    expect(html).toContain('<span style="color:var(--ansi-bright-black)">╭──╮</span>');
    expect(html).toContain("page 4 of 20");
    expect(html).toContain("columns 9–14 of 24");
    expect(html).not.toMatch(/aria-label="Next page"[^>]*disabled=""/);
    expect(html).toContain("Filters, search and column summaries are for pandas and polars DataFrames and pandas Series.");
    expect(html).not.toContain("frame-grid");
  });

  it("offers no page control for a variable that is not a table, and none that leads nowhere", () => {
    const panel = render(stateWith(variables, drawing({ name: "total", text: "╭─ total: function ─╮" })));
    expect(panel).toContain("╭─ total: function ─╮");
    expect(panel).not.toContain("page 1 of");
    expect(panel).not.toContain("<select");
    const first = render(stateWith(variables, drawing({ pages: 3, text: "x" })));
    expect(first).toMatch(/aria-label="Previous page"[^>]*disabled=""/);
  });

  it("shows a frame as a grid: a header per column to sort it and to summarise it, its rows, and the filter", () => {
    const conditions = [{ column: "age", op: "gt" as const, value: "20", value2: "" }];
    const table = { ...TABLE, rows: 1000, matched: 3, sort: "age", descending: true, filters: conditions };
    const html = render(stateWith(variables, drawing({ pages: 1, shown: 3, column_count: 3, table })));
    expect(html).toContain('<table class="frame-grid">');
    expect(html).toContain("3 of 1,000 rows");
    expect(html).toContain('aria-label="Search all columns"');
    expect(html).toMatch(/<th scope="col" aria-sort="descending" class="is-number">/);
    expect(html).toContain('aria-label="Sorted by age, descending: show the frame&#x27;s own order"');
    expect(html).toContain('aria-label="Sort by name, ascending"');
    expect(html).toContain('aria-label="Summary of score"');
    expect(html).toContain('<th scope="row" class="frame-index">r1</th>');
    expect(html).toContain('<td class="is-number">1.5</td>');
    expect(html).toContain('<td class="is-number is-missing">nan</td>');
    expect(html).toContain('<td class="is-number">2.0</td>'); // a whole number in a column of floats
    expect(html).toContain('<td class="is-missing">None</td>');
    // The pane opens on the filter of the last answer: one condition, ready to change.
    expect(html).toContain('aria-label="Conditions: all must hold"');
    expect(html).toMatch(/<select aria-label="Condition">.*<option value="gt" selected="">&gt;<\/option>/);
    expect(html).toContain('aria-label="Copy the filter and the order as code"');
    expect(html).toContain('aria-label="Show full size"');
    expect(html).not.toContain("vars-offer");
  });

  it("says why a frame shows no rows", () => {
    const failed = { ...TABLE, matched: 0, cells: [], index: [], problem: "'abc' is not a number." };
    const html = render(stateWith(variables, drawing({ table: failed })));
    expect(html).toContain('<p class="frame-line is-bad" role="alert">&#x27;abc&#x27; is not a number.</p>');
    expect(html).not.toContain("No row passes the filter.");
    const none = render(stateWith(variables, drawing({ table: { ...failed, problem: null, search: "zzz" } })));
    expect(none).toContain("0 of 3 rows");
    expect(none).toContain("No row passes the filter.");
  });

  it("says plainly that a polars LazyFrame is shown by its schema only", () => {
    const lazy = variable("lf", { type: "LazyFrame" });
    const html = render(stateWith([lazy], drawing({ name: "lf", text: "╭─ lf: LazyFrame ─╮" })));
    expect(html).toContain("A polars LazyFrame shows its schema only");
  });

  it("says in one line why the kernel cannot show the variable now, and when the variable is gone", () => {
    const busy = render(stateWith(variables, drawing({ error: "The kernel is busy running a cell." })));
    expect(busy).toContain('<p class="vars-line" role="status">The kernel is busy running a cell.</p>');
    expect(busy).not.toContain("<pre>");
    const gone = render(stateWith(variables, drawing({ name: "old", error: "The kernel has no variable named 'old'." })));
    expect(gone).toContain("The kernel has no variable named &#x27;old&#x27;.");
    expect(gone).not.toContain('aria-current="true"'); // it is not in the list any more
  });
});
