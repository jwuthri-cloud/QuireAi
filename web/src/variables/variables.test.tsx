/** The Variables pane and the drawer it is a tab of: the pure logic, the messages, and what renders. */

import { renderToString } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { type CommandContext, commandById, execute } from "../commands/commands";
import { Drawer } from "../drawer/Drawer";
import { parseDrawer } from "../drawer/stored";
import { globalKey } from "../notebook/keyboard";
import { type DrawerTab, INITIAL_UI, type UiActions, UiActionsContext, reduceUi } from "../notebook/ui";
import type { ClientMessage, KernelInfo, Variable, VarsView } from "../protocol/types";
import { NotebookClient, type SocketLike } from "../sync/client";
import { type NotebookState, reduce } from "../sync/reducer";
import { ClientProvider } from "../sync/store";
import { RUNTIME, makeSnapshot } from "../sync/testing";
import { fitColumns } from "../lib/columns";
import { askFor, askOf, columnsLabel, emptyLine, pageLabel, reversed, sortedBy, stepped, variablesKey } from "./view";

function drawing(extra: Partial<VarsView> = {}): VarsView {
  return {
    t: "vars.view",
    id: 1,
    name: "df",
    text: "",
    error: null,
    page: 0,
    pages: 1,
    offset: 0,
    shown: 0,
    column_count: 0,
    sortable: [],
    sort: null,
    descending: false,
    ...extra,
  };
}

function variable(name: string, extra: Partial<Variable> = {}): Variable {
  return { name, kind: "value", type: "int", shape: null, summary: "", cell: null, ...extra };
}

const FRAME = drawing({ pages: 20, page: 3, offset: 8, shown: 6, column_count: 24, sortable: ["name", "age", ""], sort: "age" });
const IDLE: KernelInfo = { ...RUNTIME.kernel, state: "idle" };

describe("what the pane asks for", () => {
  it("starts a variable at its first page and first columns, in its own order", () => {
    expect(askFor("df")).toEqual({ name: "df", page: 0, offset: 0, sort: null, descending: false });
  });

  it("goes on from what a drawing shows", () => {
    expect(askOf(FRAME)).toEqual({ name: "df", page: 3, offset: 8, sort: "age", descending: false });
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

  it("sorts from the first page, and a newly chosen column starts ascending", () => {
    const down = { ...FRAME, descending: true };
    expect(sortedBy(down, "name")).toEqual({ name: "df", page: 0, offset: 8, sort: "name", descending: false });
    expect(sortedBy(down, null)).toMatchObject({ sort: null, page: 0 });
    expect(reversed(FRAME)).toEqual({ name: "df", page: 0, offset: 8, sort: "age", descending: true });
    expect(reversed(down)).toMatchObject({ descending: false });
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
    const second = client.viewVariable({ ...ask, page: 2, sort: "age", descending: true });
    expect(second).toBeGreaterThan(first!);
    expect(socket.sent).toEqual([
      { t: "vars.view", id: first, name: "df", width: 96, page: 0, offset: 0, sort: null, descending: false },
      { t: "vars.view", id: second, name: "df", width: 96, page: 2, offset: 0, sort: "age", descending: true },
    ]);

    socket.onmessage?.(JSON.stringify(drawing({ id: second!, text: "drawn" })));
    expect(client.getView().state!.drawing).toMatchObject({ id: second, text: "drawn" });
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

  it("shows the drawing of the chosen variable in the theme's colours, with the controls it needs", () => {
    const text = "\u001b[1mdf\u001b[0m\u001b[36m  DataFrame\u001b[0m\n\u001b[90m╭──╮\u001b[0m";
    const html = render(stateWith(variables, { ...FRAME, text }));
    expect(html).toMatch(/aria-current="true"[^>]*><span class="name">df</);
    expect(html).toContain('<span style="color:var(--ansi-cyan)">  DataFrame</span>');
    expect(html).toContain('<span style="color:var(--ansi-bright-black)">╭──╮</span>');
    expect(html).toContain("page 4 of 20");
    expect(html).toContain("columns 9–14 of 24");
    expect(html).toMatch(/<option value="1" selected="">age<\/option>/);
    expect(html).toContain('<option value="">Not sorted</option>');
    expect(html).toMatch(/aria-label="Sorted ascending: sort descending"/);
    expect(html).not.toMatch(/aria-label="Next page"[^>]*disabled=""/);
  });

  it("offers no page or sort control for a variable that is not a table, and none that leads nowhere", () => {
    const panel = render(stateWith(variables, drawing({ name: "total", text: "╭─ total: function ─╮" })));
    expect(panel).toContain("╭─ total: function ─╮");
    expect(panel).not.toContain("page 1 of");
    expect(panel).not.toContain("<select");
    const first = render(stateWith(variables, drawing({ pages: 3, sortable: ["a"], text: "x" })));
    expect(first).toMatch(/aria-label="Previous page"[^>]*disabled=""/);
    expect(first).toMatch(/aria-label="Sorted ascending: sort descending"[^>]*disabled=""/); // not sorted yet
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
