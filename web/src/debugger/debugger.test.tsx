/** The debugger's page side: breakpoints through edits, the session from the runtime state, the questions
 * about the paused code, the keys, and the pane's markup. No DOM: editors are tested on their state. */

import { EditorState } from "@codemirror/state";
import { renderToString } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { COMMANDS } from "../commands/commands";
import { parseDrawer } from "../drawer/stored";
import type { KeyInput } from "../notebook/keyboard";
import { type UiActions, UiActionsContext } from "../notebook/ui";
import type { ClientMessage, DebugState, ServerMessage } from "../protocol/types";
import { NotebookClient, type SocketLike } from "../sync/client";
import { reduce } from "../sync/reducer";
import { ClientProvider } from "../sync/store";
import { RUNTIME, makeCell, makeSnapshot } from "../sync/testing";
import { CodeBody } from "../cells/bodies";
import { DebuggerPane } from "./DebuggerPane";
import { BreakpointStore, mapLines, toggled } from "./breakpoints";
import { debugKey, debugRefusal } from "./commands";
import { breakpointsIn, debugGutter, pausedLineIn } from "./gutter";
import { DebugLink, placeOf, sessionText } from "./link";

const SOURCE = "a = 1\nb = 2\nc = a + b\nprint(c)";

function session(extra: Partial<DebugState> = {}): DebugState {
  return {
    cell: "c2",
    paused: true,
    stop: 1,
    reason: "breakpoint",
    frames: [
      { id: 7, name: "double", line: 2, cell: "c1", file: null },
      { id: 6, name: "<module>", line: 3, cell: "c2", file: null },
    ],
    breakpoints: { c1: [2] },
    ...extra,
  };
}

function stateWith(debug: DebugState | null, cells = [makeCell("c1", { source: SOURCE }), makeCell("c2")]) {
  const snapshot = makeSnapshot(cells);
  return reduce(null, { ...snapshot, runtime: { ...RUNTIME, debug } });
}

function makeLink() {
  const posted: ClientMessage[] = [];
  const flushed: string[] = [];
  let connected = true;
  const link = new DebugLink({
    post: (message) => {
      if (connected) posted.push(message);
      return connected;
    },
    flush: async (cellId) => {
      flushed.push(cellId);
    },
  });
  return { link, posted, flushed, disconnect: () => (connected = false) };
}

describe("breakpoints through edits", () => {
  it("sets and clears a line, and keeps the lines in order", () => {
    expect(toggled([5, 2], 3)).toEqual([2, 3, 5]);
    expect(toggled([2, 3], 3)).toEqual([2]);
  });

  it("move with their line when lines come and go, and go with a line that was removed", () => {
    expect(mapLines([2, 4], SOURCE, `# setup\n${SOURCE}`)).toEqual([3, 5]);
    expect(mapLines([2, 4], SOURCE, "a = 1\nc = a + b\nprint(c)")).toEqual([3]);
    expect(mapLines([3], SOURCE, SOURCE)).toEqual([3]);
  });

  it("stay on a line that was changed in place", () => {
    expect(mapLines([3], SOURCE, "a = 1\nb = 2\nc = a * b\nprint(c)")).toEqual([3]);
  });

  it("are kept per cell; the same array comes back until they change, and a new text moves them", () => {
    const store = new BreakpointStore();
    let calls = 0;
    store.subscribe(() => (calls += 1));
    store.set("c1", [4, 2], SOURCE);
    const first = store.get("c1");
    store.set("c1", [2, 4], SOURCE);
    expect(store.get("c1")).toBe(first);
    expect(calls).toBe(1);
    store.follow("c1", `x = 0\n${SOURCE}`);
    expect(store.get("c1")).toEqual([3, 5]);
    expect(store.all()).toEqual({ c1: [3, 5] });
    store.set("c1", [], "");
    expect(store.all()).toEqual({});
  });
});

describe("the editor's gutter", () => {
  function editor(link: DebugLink, text = SOURCE): EditorState {
    return EditorState.create({ doc: text, extensions: debugGutter(link, "c1") });
  }

  it("shows the page's breakpoints and the paused line of its cell", () => {
    const { link } = makeLink();
    link.breakpoints.set("c1", [2, 4], SOURCE);
    link.follow(stateWith(session({ breakpoints: {} })));
    const state = editor(link);
    expect(breakpointsIn(state)).toEqual([2, 4]);
    expect(pausedLineIn(state)).toBe(2);
  });

  it("moves the breakpoints with their lines as the user types", () => {
    const { link } = makeLink();
    link.breakpoints.set("c1", [2, 4], SOURCE);
    const typed = editor(link).update({ changes: { from: 0, insert: "import os\n" }, userEvent: "input.type" }).state;
    expect(breakpointsIn(typed)).toEqual([3, 5]);
    const joined = typed.update({ changes: { from: typed.doc.line(2).to, to: typed.doc.line(3).from }, userEvent: "delete" }).state;
    expect(breakpointsIn(joined)).toEqual([2, 4]);
  });

  it("moves them by a diff of the lines when the whole text is replaced from outside", () => {
    const { link } = makeLink();
    link.breakpoints.set("c1", [3], SOURCE);
    const state = editor(link);
    const replaced = state.update({ changes: { from: 0, to: state.doc.length, insert: `# Claude\n${SOURCE}` } }).state;
    expect(breakpointsIn(replaced)).toEqual([4]);
  });
});

describe("the session, as the page follows it", () => {
  it("marks the line of the chosen frame, from the innermost at each stop", () => {
    const { link } = makeLink();
    link.follow(stateWith(session()));
    expect(placeOf(link.getView())).toEqual({ cell: "c1", file: null, line: 2, key: "1:0" });
    link.chooseFrame(1);
    expect(placeOf(link.getView())).toEqual({ cell: "c2", file: null, line: 3, key: "1:1" });
    link.follow(stateWith(session({ frames: session().frames.slice(1) })));
    expect(link.getView().frame).toBe(0); // a frame no longer there
    link.follow(stateWith(session({ stop: 2 })));
    expect(link.getView().frame).toBe(0);
    link.follow(stateWith(session({ paused: false, frames: [] })));
    expect(placeOf(link.getView())).toBeNull();
  });

  it("takes the breakpoints of the session once, so a later edit here is not undone", () => {
    const { link } = makeLink();
    link.follow(stateWith(session({ breakpoints: { c1: [3] } })));
    expect(link.breakpoints.get("c1")).toEqual([3]);
    link.breakpoints.set("c1", [4], SOURCE);
    link.follow(stateWith(session({ breakpoints: { c1: [3] }, stop: 2 })));
    expect(link.breakpoints.get("c1")).toEqual([4]);
    link.follow(stateWith(session({ breakpoints: { c1: [1, 3] }, stop: 3 })));
    expect(link.breakpoints.get("c1")).toEqual([1, 3]);
  });

  it("sends a cell's new breakpoints to a running session, after the cell's text", async () => {
    const { link, posted, flushed } = makeLink();
    link.setLines("c1", [1], SOURCE);
    expect(posted).toEqual([]);
    link.follow(stateWith(session()));
    link.setLines("c1", [1, 4], SOURCE);
    await Promise.resolve();
    expect(flushed).toEqual(["c1"]);
    expect(posted).toEqual([{ t: "debug.breakpoints", cell: "c1", lines: [1, 4] }]);
  });

  it("asks about the paused code and takes each answer by its number", async () => {
    const { link, posted, disconnect } = makeLink();
    const scopes = link.variables({ frame: 7 });
    const value = link.evaluate(7, "a * 3");
    expect(posted).toEqual([
      { t: "debug.vars", id: 1, frame: 7, ref: null },
      { t: "debug.eval", id: 2, frame: 7, expression: "a * 3" },
    ]);
    link.receive({ t: "debug.eval", id: 2, result: { name: "a * 3", value: "60", type: "int", ref: 0 }, error: null });
    link.receive({ t: "debug.vars", id: 1, variables: [], error: "The debugger cannot answer: the code is not paused." });
    expect((await value).value?.value).toBe("60");
    expect(await scopes).toEqual({ value: null, error: "The debugger cannot answer: the code is not paused." });

    const lost = link.variables({ ref: 3 });
    link.disconnected();
    expect((await lost).error).toMatch(/Not connected/);
    disconnect();
    expect((await link.evaluate(7, "a")).error).toMatch(/Not connected/);
  });

  it("says in one line where the code is", () => {
    const name = (cellId: string) => `@${cellId.slice(1)}`;
    expect(sessionText(null, name)).toBe("No cell is running under the debugger.");
    expect(sessionText(session({ paused: false, frames: [] }), name)).toBe("Running @2 under the debugger…");
    expect(sessionText(session(), name)).toBe("Paused at a breakpoint in @1, line 2.");
    const library = session({ reason: "step", frames: [{ id: 1, name: "f", line: 9, cell: null, file: "/work/tools.py" }] });
    expect(sessionText(library, name)).toBe("Paused after a step in tools.py, line 9.");
  });
});

describe("commands and keys", () => {
  const key = (k: string, extra: Partial<KeyInput> = {}): KeyInput => ({
    key: k,
    shift: false,
    mod: false,
    alt: false,
    selection: false,
    ...extra,
  });

  it("maps the debugger's keys, and leaves the keys that move the code to the browser with no session", () => {
    expect(debugKey(key("Enter", { alt: true, shift: true }), false)).toBe("cell.debug");
    expect(debugKey(key("F9"), false)).toBe("debug.breakpoint");
    expect(debugKey(key("F8"), false)).toBeNull();
    expect([key("F8"), key("F10"), key("F11"), key("F11", { shift: true }), key("F8", { shift: true })].map((input) => debugKey(input, true))).toEqual([
      "debug.continue",
      "debug.next",
      "debug.step-in",
      "debug.step-out",
      "debug.stop",
    ]);
    expect(debugKey(key("Enter", { shift: true }), true)).toBeNull(); // run and go to the next
    expect(debugKey(key("F10", { mod: true }), true)).toBeNull();
  });

  it("are commands with the keys they show, and the drawer keeps the Debugger tab", () => {
    const ids = new Map(COMMANDS.map((command) => [command.id, command.keys]));
    expect(ids.get("cell.debug")).toBe("⌥⇧↵");
    expect(ids.get("debug.next")).toBe("F10");
    expect(ids.has("view.debugger")).toBe(true);
    expect(parseDrawer("shown", "debugger")).toBe("debugger");
  });

  it("refuses what the debugger cannot run, with the reason", () => {
    expect(debugRefusal(makeCell("a"), null)).toBeNull();
    expect(debugRefusal(makeCell("a", { kind: "markdown" }), null)).toMatch(/Only a code cell/);
    expect(debugRefusal(makeCell("a", { metadata: { quire: { arm: { group: "g", id: "a" } } } }), null)).toMatch(/arm/);
    expect(debugRefusal(makeCell("a"), "no debugpy")).toBe("This kernel cannot debug: no debugpy.");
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
  deliver(message: ServerMessage): void {
    this.onmessage?.(JSON.stringify(message));
  }
}

describe("the client", () => {
  function connect() {
    const socket = new FakeSocket();
    const client = new NotebookClient("ws://test/ws?path=nb.ipynb", () => socket);
    client.start();
    socket.onopen?.();
    socket.deliver(makeSnapshot([makeCell("c1", { source: SOURCE }), makeCell("c2")]));
    return { client, socket };
  }

  it("starts a debug run with this page's breakpoints, and follows the session in the runtime state", async () => {
    const { client, socket } = connect();
    client.debug.setLines("c1", [2], SOURCE);
    await client.debugCell("c2");
    expect(socket.sent.at(-1)).toEqual({ t: "debug.start", cell: "c2", breakpoints: { c1: [2] } });
    socket.deliver({ t: "runtime", runtime: { ...RUNTIME, debug: session() } });
    expect(client.debug.getView().session?.stop).toBe(1);
    const answer = client.debug.variables({ ref: 4 });
    socket.deliver({ t: "debug.vars", id: 1, variables: [{ name: "x", value: "1", type: "int", ref: 0 }], error: null });
    expect((await answer).value).toEqual([{ name: "x", value: "1", type: "int", ref: 0 }]);
    expect(client.getView().state?.runtime.debug?.cell).toBe("c2");
  });
});

describe("static code", () => {
  it("draws the breakpoints and the paused line of the cell over its code", () => {
    const client = new NotebookClient("ws://test", () => new FakeSocket());
    client.debug.breakpoints.set("c1", [3, 9], SOURCE); // line 9 is past the end: not drawn
    client.debug.follow(stateWith(session({ breakpoints: {} })));
    const cell = makeCell("c1", { source: SOURCE });
    const html = renderToString(
      <ClientProvider client={client}>
        <UiActionsContext value={{ run() {}, select() {}, edit() {} } as unknown as UiActions}>
          <CodeBody cell={cell} source={SOURCE} selected={false} editing={false} focusPoint={null} diffBefore={null} running={false} />
        </UiActionsContext>
      </ClientProvider>,
    );
    expect(html).toContain('class="code-mark code-mark--paused" style="--line:1"');
    expect(html).toContain('style="--line:2" aria-label="Breakpoint on line 3"');
    expect(html).not.toContain("line 9");
  });
});

describe("the Debugger pane", () => {
  const actions = { run() {}, select() {} } as unknown as UiActions;

  function render(debug: DebugState | null, frame = 0): string {
    const client = new NotebookClient("ws://test", () => new FakeSocket());
    const state = stateWith(debug, [makeCell("c1", { source: SOURCE }), makeCell("c2")]);
    client.debug.follow(state);
    if (frame !== 0) client.debug.chooseFrame(frame);
    return renderToString(
      <ClientProvider client={client}>
        <UiActionsContext value={actions}>
          <DebuggerPane state={state} tabs={null} onHide={() => {}} />
        </UiActionsContext>
      </ClientProvider>,
    );
  }

  it("says how to start when no cell runs under the debugger, and why when the kernel cannot", () => {
    expect(render(null)).toContain("Click beside a line of a code cell to set a breakpoint");
    const client = new NotebookClient("ws://test", () => new FakeSocket());
    const off = reduce(null, { ...makeSnapshot([]), runtime: { ...RUNTIME, kernel: { ...RUNTIME.kernel, debugger: "no debugpy" } } });
    const html = renderToString(
      <ClientProvider client={client}>
        <UiActionsContext value={actions}>
          <DebuggerPane state={off} tabs={null} onHide={() => {}} />
        </UiActionsContext>
      </ClientProvider>,
    );
    expect(html).toContain("This kernel cannot debug: no debugpy.");
  });

  it("lists the call stack with the cell and line of each frame, and offers the controls while paused", () => {
    const html = render(session(), 1);
    expect(html).toContain("Paused at a breakpoint in @1, line 2.");
    expect(html).toMatch(/double<\/span><span class="where">@1, line 2/);
    expect(html).toMatch(/aria-current="true"[^>]*><span class="name">&lt;module&gt;/);
    expect(html).toContain('aria-label="Step over (F10)"');
    expect(html).not.toMatch(/aria-label="Step over \(F10\)"[^>]*disabled/);
  });

  it("keeps only Stop while the code runs", () => {
    const html = render(session({ paused: false, frames: [] }));
    expect(html).toContain("The code runs. It pauses at the next breakpoint.");
    expect(html).toMatch(/disabled=""[^>]*aria-label="Continue \(F8\)"|aria-label="Continue \(F8\)"[^>]*disabled=""/);
    expect(html).not.toMatch(/aria-label="Stop: end the session and interrupt the run \(⇧F8\)"[^>]*disabled=""/);
  });
});
