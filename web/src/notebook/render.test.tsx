/**
 * Render smoke tests. There is no DOM in the test run, so these render to a string: they prove that
 * every cell kind, output type and turn state renders without throwing and carries its key markup.
 */

import { renderToString } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { COMMANDS } from "../commands/commands";
import { Panel } from "../panel/Panel";
import type { Cell, ContextReport, Output, Turn } from "../protocol/types";
import { NotebookClient } from "../sync/client";
import { type NotebookState, reduce } from "../sync/reducer";
import { ClientProvider } from "../sync/store";
import { makeCell, makeSnapshot, makeTurn } from "../sync/testing";
import { Notebook } from "./Notebook";
import { Toolbar } from "./Toolbar";
import { kernelTitle } from "./TopBar";
import { commandKey, globalKey } from "./keyboard";
import { INITIAL_UI, type UiActions, UiActionsContext, type UiState } from "./ui";

const PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==";

const OUTPUTS: Output[] = [
  { output_type: "stream", name: "stdout", text: "\u001b[31mred\u001b[0m plain\n" },
  { output_type: "stream", name: "stderr", text: "warning\n" },
  { output_type: "execute_result", data: { "text/plain": "42" }, execution_count: 1 },
  { output_type: "display_data", data: { "image/png": PNG, "text/plain": "<Figure>" }, metadata: { "image/png": { width: 320 } } },
  { output_type: "display_data", data: { "application/json": { a: [1, 2] } } },
  { output_type: "display_data", data: { "text/markdown": "**bold** and $x^2$" } },
  { output_type: "display_data", data: { "application/x-unknown": "?" } },
  { output_type: "display_data", data: { "text/plain": { not: "text" } } },
  {
    output_type: "display_data",
    data: { "application/vnd.jupyter.widget-view+json": { model_id: "saved", version_major: 2 }, "text/plain": "IntSlider(value=3)" },
  },
  { output_type: "error", ename: "ZeroDivisionError", evalue: "division by zero", traceback: ["\u001b[0;31mZeroDivisionError\u001b[0m: division by zero"] },
];

const TURN: Turn = makeTurn("t1", {
  cell: "ask",
  prompt: "Why is $df flat in @2?",
  answer: "The **learning rate** is `0`.",
  thinking: "Look at the scheduler.",
  tools: [
    { id: "k1", name: "inspect_variable", input: { name: "df" }, status: "done", summary: "1,000 × 5", cell: null },
    { id: "k2", name: "edit_cell", input: { cell: "fix", source: "x = total" }, status: "done", summary: "1 line", cell: "fix" },
    { id: "k3", name: "run_scratch", input: { code: "train(steps=50)" }, status: "wait", summary: "", cell: null },
  ],
  permission: { id: "p1", tool: "run_scratch", title: "Run scratch code", detail: "train(steps=50)", call: "k3" },
  checkpoint: {
    cells: [
      { id: "fix", change: "edited", state: "open", before: "x = 400\ny = 1" },
      { id: "new", change: "created", state: "conflict", before: null },
    ],
    kernel: { ran: ["fix"], scratch: 1, new: ["ax"], rebound: ["df"] },
  },
  context_tokens: 3400,
});

const REPORT: ContextReport = {
  turn: "t1",
  mode: "delta",
  tokens: 3400,
  budget: 6000,
  sections: [
    { key: "cells", title: "Cell inventory", tokens: 1300, text: "1 markdown …" },
    { key: "delta", title: "Changed since the last turn", tokens: 300, text: "c2 edited" },
  ],
};

function state(): NotebookState {
  const cells = [
    makeCell("title", { kind: "markdown", source: "# Why does it flatline?\n\nSee $x^2$ and `code`." }),
    makeCell("out", { source: "import pandas as pd\ndf = pd.read_csv('m.csv')", outputs: OUTPUTS, execution_count: 1 }),
    makeCell("fix", { source: "x = total\ny = 1", execution_count: 2 }),
    makeCell("ask", { kind: "agent", source: TURN.prompt }),
    makeCell("old", { kind: "agent", source: "Earlier question", metadata: { quire: { answer: "Stored *answer*." } } }),
    makeCell("new", { source: "ax = df.plot()", metadata: { quire: { pinned: true, hidden: true } } }),
    makeCell("raw", { kind: "raw", source: "raw text" }),
    makeCell("empty", { kind: "markdown" }),
  ];
  let folded = reduce(null, makeSnapshot(cells, { turns: [TURN, makeTurn("t2", { status: "error", error: "boom" })] }));
  folded = reduce(folded, { t: "context.report", report: REPORT });
  return {
    ...folded,
    runtime: { ...folded.runtime, running: "out", queued: ["fix"], stale: ["new"] },
  };
}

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

function render(ui: UiState, what: "notebook" | "panel" | "toolbar", current: NotebookState = state()): string {
  const client = new NotebookClient("ws://test/ws", () => {
    throw new Error("the render tests never connect");
  });
  const mentions = () => ({ cells: [], variables: [] });
  const html = renderToString(
    <ClientProvider client={client}>
      <UiActionsContext value={ACTIONS}>
        {what === "notebook" && (
          <Notebook state={current} drafts={{ fix: "x = total\ny = 2" }} ui={ui} mentions={mentions} />
        )}
        {what === "panel" && <Panel state={current} ui={ui} composer={{ current: null }} mentions={mentions} />}
        {what === "toolbar" && <Toolbar state={current} ui={ui} sidebar={null} />}
      </UiActionsContext>
    </ClientProvider>,
  );
  // React marks the border between adjacent text nodes with an empty comment; the tests read text.
  return html.replaceAll("<!-- -->", "");
}

describe("Notebook", () => {
  const html = render(INITIAL_UI, "notebook");

  it("renders text cells as markdown with maths", () => {
    expect(html).toContain("<h1>Why does it flatline?</h1>");
    expect(html).toContain("katex");
    expect(html).toContain("Empty text cell");
  });

  it("highlights static code and marks running, queued and stale cells", () => {
    expect(html).toContain('<span class="tok-k">import</span>');
    expect(html).toContain('class="spinner"');
    expect(html).toContain("[…]");
    expect(html).toContain('class="stale"');
  });

  it("renders every output type, and a notice for the ones it cannot show", () => {
    expect(html).toContain("color:var(--ansi-red)");
    expect(html).toContain("out-stderr");
    expect(html).toContain(`src="data:image/png;base64,${PNG}"`);
    expect(html).toContain('width="320"');
    expect(html).toContain("&quot;a&quot;: [");
    expect(html).toContain("<strong>bold</strong>");
    expect(html).toContain("No viewer for this output (application/x-unknown)");
    expect(html).toContain("This output is malformed: text/plain must be text.");
    expect(html).toContain("out-error");
  });

  it("says that a widget of a saved notebook has no kernel session, and does not show its text stand-in", () => {
    expect(html).toContain("This widget&#x27;s kernel session is over. Run the cell again.");
    expect(html).not.toContain("IntSlider(value=3)");
  });

  it("shows Claude's edit as a diff against the local draft, with Keep and Undo", () => {
    expect(html).toContain("ln ln-del");
    expect(html).toContain("ln ln-add");
    expect(html).toContain("edited by Claude");
    expect(html).toContain("written by Claude");
    expect(html).toContain("Undo anyway");
    expect(html).toContain("is-proposed is-new");
  });

  it("renders a live agent turn: mentions, trace, approval, answer, kernel effects", () => {
    expect(html).toContain('<span class="mention">$df</span>');
    expect(html).toContain('<span class="mention">@2</span>');
    expect(html).toContain("tool is-wait");
    expect(html).toContain("Run scratch code");
    expect(html).toContain("<strong>learning rate</strong>");
    expect(html).toContain("Kernel effects");
    expect(html).toContain("Keep all");
    expect(html).toContain("3.4k tok");
  });

  it("falls back to the stored answer when the turn is not in this session", () => {
    expect(html).toContain("Stored <em>answer</em>.");
  });

  it("offers a reply under an answer, not under a turn that is still running", () => {
    expect(html.split('class="reply-open"').length - 1).toBe(1);
  });

  it("folds a collapsed question to one line each, and offers a reply only at the end of a thread", () => {
    const answered = (id: string, extra: object = {}) =>
      makeCell(id, { kind: "agent", source: `question ${id}`, metadata: { quire: { answer: `**Answer** ${id}`, ...extra } } });
    const thread = reduce(null, makeSnapshot([answered("q1", { collapsed: true }), answered("q2"), answered("q3")]));
    const folded = render(INITIAL_UI, "notebook", thread);
    expect(folded.split('class="fold"').length - 1).toBe(1);
    expect(folded).toContain('<span class="a">Answer q1</span>');
    expect(folded).not.toContain("<strong>Answer</strong> q1");
    expect(folded).toContain('aria-label="Expand"');
    expect(folded.split('class="reply-open"').length - 1).toBe(1); // under q3 only: q1 and q2 have their follow-up
  });

  it("hides the outputs of a collapsed code cell behind one line: how many, and whether one is an error", () => {
    const page = (cell: Cell) => render(INITIAL_UI, "notebook", reduce(null, makeSnapshot([cell])));
    const shown = page(makeCell("c", { outputs: OUTPUTS }));
    expect(shown).toContain('aria-label="Hide outputs"');
    expect(shown).toContain("out-stderr");
    const hidden = page(makeCell("c", { outputs: OUTPUTS, metadata: { quire: { collapsed: true } } }));
    expect(hidden).toContain(`${OUTPUTS.length} outputs hidden, with an error`);
    expect(hidden).toContain('aria-label="Show outputs"');
    expect(hidden).not.toContain("out-stderr");
    const quiet = page(makeCell("c", { outputs: OUTPUTS.slice(0, 1), metadata: { quire: { collapsed: true } } }));
    expect(quiet).toContain(">1 output hidden</button>");
    expect(page(makeCell("c"))).not.toContain("outs-rail"); // no output: nothing to click on
  });

  it("keeps a mermaid block as its source until the diagram is drawn, and other blocks as code", () => {
    const text = "```mermaid\ngraph TD\n  A --> B\n```\n\n```python\nx = 1\n```";
    const drawn = render(INITIAL_UI, "notebook", reduce(null, makeSnapshot([makeCell("m", { kind: "markdown", source: text })])));
    expect(drawn).toContain('<pre class="mermaid-src"><code>graph TD\n  A --&gt; B</code></pre>');
    expect(drawn).toMatch(/<div class="mermaid-block"><button class="mermaid-toggle">Source<\/button>/);
    expect(drawn).toContain('<pre><code class="language-python">x = 1\n</code></pre>');
  });

  it("shows each cell's place as it is written in a prompt", () => {
    expect(html.split('class="cell-pos"').length - 1).toBe(8);
    expect(html).toMatch(/class="cell-pos"[^>]*>@4<\/span>/);
  });

  it("mounts an editor host only for the selected cell", () => {
    expect(html).not.toContain('class="editor"');
    const selected = render({ ...INITIAL_UI, selected: "out" }, "notebook");
    expect(selected.split('class="editor"')).toHaveLength(2);
    expect(selected).toContain("cell is-selected");
    const editing = render({ ...INITIAL_UI, selected: "title", mode: "edit" }, "notebook");
    expect(editing).toContain("cell is-selected is-editing");
  });
});

describe("Panel", () => {
  it("lists cell turns as links, shows the inspected context and panel turns in full", () => {
    const html = render({ ...INITIAL_UI, inspector: "t1" }, "panel");
    expect(html).toContain("cell 4");
    expect(html).toContain("Context sent · changes only");
    expect(html).toContain('<button class="ctx-link">system prompt</button>'); // the way to the prompt editor
    expect(html).toContain("3.4k of 6k");
    expect(html).toContain("ctx-row is-delta");
    expect(html).toContain("msg-user");
    expect(html).toContain("boom");
    expect(html).toContain("new session");
  });

  it("names the open chat in the header; a new chat starts from its menu, not from a second button", () => {
    const html = render(INITIAL_UI, "panel");
    expect(html).toContain('<span class="name">New chat</span>');
    expect(html).not.toContain('aria-label="New chat"');
    const chats = [
      { id: "a", title: "why is the loss flat?", updated_at: 1, turns: 2, backend: "claude" as const },
      { id: "b", title: "", updated_at: 2, turns: 0, backend: "claude" as const },
    ];
    const named = { ...state(), agent: { ...state().agent, chat: "a", chats } };
    expect(render(INITIAL_UI, "panel", named)).toContain('<span class="name">why is the loss flat?</span>');
  });

  it("lists the files sent with a message, and offers to attach some", () => {
    const sent = makeTurn("t3", { attachments: [{ name: "plot.png", media_type: "image/png", size: 20_480 }] });
    const html = render(INITIAL_UI, "panel", { ...state(), turns: [sent] });
    expect(html).toMatch(/class="file-chip" title="plot.png">.*<span class="name">plot.png<\/span><span class="size">20 KB<\/span>/);
    expect(html).toContain('aria-label="Attach images or text files"');
  });

  it("holds the mode and the model in the message box", () => {
    const html = render(INITIAL_UI, "panel");
    expect(html).toMatch(/aria-pressed="true"[^>]*>Ask</);
    expect(html).toContain('aria-label="Claude model"');
    expect(html).toContain("Default model");
    const flagged = { ...state(), agent: { ...state().agent, model_choice: "claude-custom-1" } };
    expect(render(INITIAL_UI, "panel", flagged)).toMatch(/<option value="claude-custom-1" selected="">/);
  });
});

describe("Toolbar", () => {
  it("has a button per frequent command, named by the command and its key", () => {
    const html = render({ ...INITIAL_UI, selected: "ask" }, "toolbar");
    expect(html).toContain('aria-label="Run cell and go to the next" title="Run cell and go to the next (⇧↵)"');
    expect(html).toContain('title="Cut cell (x)"');
    expect(html).toContain('title="Delete cell (d d)"');
    expect(html).toContain('title="Show all commands (⌘⇧P)"');
    expect(html).toContain('aria-pressed="false" title="Show or hide the terminal (⌘J)"');
    expect(render({ ...INITIAL_UI, drawer: "terminal" }, "toolbar")).toContain('aria-pressed="true" title="Show or hide the terminal');
    expect(html).toContain('aria-pressed="false" title="Show or hide the variables (⌘⇧I)"');
    expect(render({ ...INITIAL_UI, drawer: "variables" }, "toolbar")).toContain('aria-pressed="true" title="Show or hide the variables');
    expect(html).toMatch(/<option value="agent" selected="">Ask Claude<\/option>/);
    expect(html).toMatch(/aria-label="Interrupt kernel"[^>]*disabled=""/); // the kernel is not busy
    expect(html).not.toMatch(/aria-label="Cut cell"[^>]*disabled=""/);
  });

  it("turns off the buttons that need a cell when none is selected", () => {
    const html = render(INITIAL_UI, "toolbar");
    expect(html).toMatch(/aria-label="Cut cell"[^>]*disabled=""/);
    expect(html).not.toMatch(/aria-label="Paste cell below"[^>]*disabled=""/);
    expect(html).not.toMatch(/aria-label="Run all code cells"[^>]*disabled=""/);
  });
});

describe("commands", () => {
  it("has a command for every key the keyboard map can produce", () => {
    const ids = new Set(COMMANDS.map((command) => command.id));
    const press = (key: string, held: { shift?: boolean; mod?: boolean } = {}) => ({
      key,
      shift: held.shift ?? false,
      mod: held.mod ?? false,
      alt: false,
      selection: false,
    });
    const produced = [
      ...["j", "k", "ArrowUp", "ArrowDown", "Enter", "a", "b", "c", "m", "y", "r", "o", "x", "v", "z", "f"].map(
        (key) => commandKey(press(key), null).command,
      ),
      ...["d", "i", "0"].map((key) => commandKey(press(key), key).command),
      ...["x", "c", "v", "Enter"].map((key) => commandKey(press(key, { mod: true }), null).command),
      commandKey(press("Enter", { shift: true }), null).command,
      globalKey(press("s", { mod: true })),
      globalKey(press("k", { mod: true })),
      globalKey(press("j", { mod: true })),
      globalKey(press("f", { mod: true })),
      globalKey(press("g", { mod: true, shift: true })),
      globalKey(press("p", { mod: true, shift: true })),
      globalKey(press("i", { mod: true, shift: true })),
    ];
    expect(produced.every((id) => id !== null && ids.has(id))).toBe(true);
    expect(ids.size).toBe(COMMANDS.length);
  });
});

describe("the kernel pill", () => {
  const kernel = makeSnapshot([]).runtime.kernel;

  it("says on hover which interpreter runs the code and which rich draws the output", () => {
    expect(kernelTitle(kernel)).toBe("The kernel starts when you run a cell");
    const python = "/work/.venv/bin/python";
    expect(kernelTitle({ ...kernel, python })).toBe(python);
    const rich = "rich 15.0.0, from the notebook's environment";
    expect(kernelTitle({ ...kernel, python, rich })).toBe(`${python}\nOutput: ${rich}`);
  });
});
