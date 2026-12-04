/** Find and replace: the search itself, the marks in an editor's state, and the bar's markup. No DOM. */

import { EditorState } from "@codemirror/state";
import { EditorView } from "@codemirror/view";
import { renderToString } from "react-dom/server";
import { afterEach, describe, expect, it } from "vitest";
import { COMMANDS } from "../commands/commands";
import { commandKey, globalKey } from "../notebook/keyboard";
import { INITIAL_UI, type UiActions, UiActionsContext, type UiState, reduceUi } from "../notebook/ui";
import { NotebookClient } from "../sync/client";
import { reduce } from "../sync/reducer";
import { ClientProvider } from "../sync/store";
import { makeCell, makeSnapshot } from "../sync/testing";
import { FindBar } from "./FindBar";
import { CellEditors } from "./editors";
import { locate } from "./pageMarks";
import {
  type FindOptions,
  type Match,
  type Search,
  applyEdits,
  compile,
  countLabel,
  editorText,
  findMatches,
  neighbour,
  replaceAll,
  replaceOne,
  replacedLabel,
} from "./search";

const PLAIN: FindOptions = { matchCase: false, wholeWord: false, regex: false };

function search(query: string, options: Partial<FindOptions> = {}): Search {
  const compiled = compile(query, { ...PLAIN, ...options });
  if (compiled.search === null) throw new Error(`'${query}' does not compile: ${compiled.error}`);
  return compiled.search;
}

const CELLS = [
  { id: "a", text: "df = load()\nprint(df)" },
  { id: "b", text: "# The DF is flat" },
  { id: "c", text: "" },
  { id: "d", text: "pdf = df.plot()" },
];
const ORDER = CELLS.map((cell) => cell.id);

const places = (matches: readonly Match[]) => matches.map((match) => `${match.cell}:${match.from}-${match.to}`);
const spans = (text: string, query: Search) => places(findMatches([{ id: "t", text }], query)).map((place) => place.slice(2));

describe("find", () => {
  it("finds the matches in every cell, in the order of the cells", () => {
    expect(places(findMatches(CELLS, search("df")))).toEqual(["a:0-2", "a:18-20", "b:6-8", "d:1-3", "d:6-8"]);
    expect(findMatches(CELLS, search("nothing"))).toEqual([]);
  });

  it("matches the case and whole words only when asked", () => {
    expect(places(findMatches(CELLS, search("df", { matchCase: true })))).toEqual(["a:0-2", "a:18-20", "d:1-3", "d:6-8"]);
    expect(places(findMatches(CELLS, search("df", { wholeWord: true })))).toEqual(["a:0-2", "a:18-20", "b:6-8", "d:6-8"]);
    expect(spans("café caf", search("caf", { wholeWord: true }))).toEqual(["5-8"]); // é is a letter
    expect(spans("a +x b+x", search("+x", { wholeWord: true }))).toEqual(["2-4"]);
  });

  it("takes the query as plain text unless it is a regular expression", () => {
    expect(spans("a.b axb", search("a.b"))).toEqual(["0-3"]);
    expect(spans("a.b axb", search("a.b", { regex: true }))).toEqual(["0-3", "4-7"]);
    expect(spans("f(x) + [y]", search("(x) + ["))).toEqual(["1-8"]);
    expect(spans("ab ab", search("a|b", { regex: true, wholeWord: true }))).toEqual([]);
  });

  it("says why a regular expression is invalid instead of throwing", () => {
    const broken = compile("(", { ...PLAIN, regex: true });
    expect(broken.search).toBeNull();
    expect(broken.error).toMatch(/^Invalid regular expression: \S/);
    expect(broken.error).not.toContain("/(/"); // the reason, not the pattern again
    expect(compile("(", PLAIN).error).toBeNull();
    expect(compile("", { ...PLAIN, regex: true })).toEqual({ search: null, error: null });
  });

  it("anchors ^ and $ at the lines, and leaves out empty matches", () => {
    expect(spans("x\n  # one\ny # two", search("^\\s*#.*$", { regex: true }))).toEqual(["2-9"]);
    expect(spans("axxb", search("x*", { regex: true }))).toEqual(["1-3"]);
    expect(spans("a\nb", search("^", { regex: true }))).toEqual([]);
  });

  it("counts offsets as strings and the editors do", () => {
    expect(spans("🙂 df", search("df"))).toEqual(["3-5"]);
    expect(spans("🙂🙂", search(".", { regex: true }))).toEqual(["0-2", "2-4"]); // never half a character
    expect(spans(editorText("a\r\ndf\rdf"), search("df"))).toEqual(["2-4", "5-7"]); // a line break is one "\n" there
  });
});

describe("replace", () => {
  it("replaces the match it is given and no other", () => {
    const text = "df = df + df";
    const edit = replaceOne(text, search("df"), { from: 5, to: 7 }, "frame");
    expect(edit).toEqual({ from: 5, to: 7, insert: "frame" });
    expect(applyEdits(text, [edit!])).toBe("df = frame + df");
  });

  it("replaces nothing where the text has no match any more", () => {
    expect(replaceOne("df = df", search("df"), { from: 1, to: 3 }, "x")).toBeNull();
    expect(replaceOne("df = df", search("df"), { from: 5, to: 8 }, "x")).toBeNull();
    expect(replaceOne("", search("df"), { from: 0, to: 2 }, "x")).toBeNull();
  });

  it("puts groups into the replacement only for a regular expression", () => {
    const mail = "to bob@example";
    const groups = replaceOne(mail, search("(\\w+)@(\\w+)", { regex: true }), { from: 3, to: 14 }, "$2 at $1");
    expect(groups?.insert).toBe("example at bob");
    expect(replaceOne("cost", search("cost"), { from: 0, to: 4 }, "$1 $& $$")?.insert).toBe("$1 $& $$");
  });

  it("expands a replacement as JavaScript's own replace does", () => {
    const text = "x = alpha.beta + gamma.delta";
    const cases: [query: string, templates: string[]][] = [
      ["(\\w+)\\.(\\w+)", ["$2.$1", "$$1", "[$&]", "$0 $3 $10 $01 $9", "$<name>", "$`|$'", "$", "$2$1$", "$<$1>"]],
      ["(?<left>\\w+)\\.(?<right>\\w+)", ["$<right>.$<left>", "$<none>!", "$<left", "$<>", "$1$<right>"]],
      ["(al)|(ga)", ["<$1$2>"]], // a group that took no part is empty
      ["(a)(b)?(c)?(d)?(e)?(f)?(g)?(h)?(i)?(j)?(l)", ["$11$1", "$110", "$12"]],
    ];
    for (const [query, templates] of cases) {
      const found = search(query, { regex: true, matchCase: true });
      for (const template of templates) {
        const [change] = replaceAll([{ id: "a", text }], found, template);
        expect(change?.text, `${query} -> ${template}`).toBe(text.replace(found.pattern, template));
      }
    }
  });

  it("replaces every match in every cell, and says how many", () => {
    const changes = replaceAll(CELLS, search("df", { wholeWord: true }), "frame");
    expect(changes.map((change) => [change.cell, change.edits.length, change.text])).toEqual([
      ["a", 2, "frame = load()\nprint(frame)"],
      ["b", 1, "# The frame is flat"],
      ["d", 1, "pdf = frame.plot()"],
    ]);
    expect(replacedLabel(4, 3)).toBe("Replaced 4 matches in 3 cells");
    expect(replacedLabel(1, 1)).toBe("Replaced 1 match in 1 cell");
    expect(replaceAll(CELLS, search("nothing"), "x")).toEqual([]);
  });

  it("can delete the matches: the replacement may be empty", () => {
    expect(replaceAll([{ id: "a", text: "a, b, c" }], search(", "), "")[0]?.text).toBe("abc");
  });
});

describe("stepping through the matches", () => {
  const matches = findMatches(CELLS, search("df"));
  const [a0, a18, b6, d1, d6] = matches as [Match, Match, Match, Match, Match];

  it("goes to the next and the previous match across cells, and round at the ends", () => {
    expect(neighbour(matches, ORDER, a18, 1)).toBe(b6);
    expect(neighbour(matches, ORDER, d6, 1)).toBe(a0);
    expect(neighbour(matches, ORDER, b6, -1)).toBe(a18);
    expect(neighbour(matches, ORDER, a0, -1)).toBe(d6);
  });

  it("starts from the top of the selected cell", () => {
    const top = (cell: string): Match => ({ cell, from: 0, to: 0 });
    expect(neighbour(matches, ORDER, top("a"), 1)).toBe(a0);
    expect(neighbour(matches, ORDER, top("c"), 1)).toBe(d1); // no match in the cell itself
    expect(neighbour(matches, ORDER, top("c"), -1)).toBe(b6);
    expect(neighbour(matches, ORDER, top("a"), -1)).toBe(d6);
  });

  it("goes on from the end of a replacement", () => {
    expect(neighbour(matches, ORDER, { cell: "a", from: 5, to: 5 }, 1)).toBe(a18);
    expect(neighbour(matches, ORDER, { cell: "d", from: 8, to: 8 }, 1)).toBe(a0);
  });

  it("starts at the first or the last match without a place, or from a cell that is gone", () => {
    expect(neighbour(matches, ORDER, null, 1)).toBe(a0);
    expect(neighbour(matches, ORDER, null, -1)).toBe(d6);
    expect(neighbour(matches, ORDER, { cell: "gone", from: 4, to: 6 }, 1)).toBe(a0);
    expect(neighbour(matches, ORDER, { cell: "gone", from: 4, to: 6 }, -1)).toBe(d6);
    expect(neighbour([], ORDER, a0, 1)).toBeNull();
  });

  it("shows where the bar is among the matches", () => {
    expect(countLabel(12, 2)).toBe("3 of 12");
    expect(countLabel(12, -1)).toBe("12 matches");
    expect(countLabel(1, -1)).toBe("1 match");
    expect(countLabel(0, -1)).toBe("No matches");
  });
});

describe("marks on the matches", () => {
  let editors = new CellEditors();
  afterEach(() => {
    editors = new CellEditors();
  });

  /** The marks an editor with this state draws, as "from-to classes". */
  function marks(state: EditorState): string[] {
    const found: string[] = [];
    for (const set of state.facet(EditorView.decorations)) {
      if (typeof set === "function") continue;
      set.between(0, state.doc.length, (from, to, mark) => {
        found.push(`${from}-${to} ${String(mark.spec.class)}`);
      });
    }
    return found;
  }

  it("marks every match in an editor, and the selected one as the match the bar is at", () => {
    editors.show(search("df"));
    const state = EditorState.create({ doc: "df = pdf", selection: { anchor: 6, head: 8 }, extensions: editors.extension("a") });
    expect(marks(state)).toEqual(["0-2 find-match", "6-8 find-match find-match--current"]);
    // Typing moves the marks; moving the cursor leaves no match as the current one.
    const typed = state.update({ changes: { from: 0, insert: "x" } }).state;
    expect(marks(typed)).toEqual(["1-3 find-match", "7-9 find-match find-match--current"]);
    expect(marks(typed.update({ selection: { anchor: 0 } }).state)).toEqual(["1-3 find-match", "7-9 find-match"]);
  });

  it("marks nothing in an editor that opens while the bar is closed", () => {
    expect(marks(EditorState.create({ doc: "df = pdf", extensions: editors.extension("a") }))).toEqual([]);
  });

  it("marks the matches of one notebook only: each open notebook has its own editors", () => {
    const other = new CellEditors();
    editors.show(search("df"));
    expect(marks(EditorState.create({ doc: "df = pdf", extensions: other.extension("a") }))).toEqual([]);
    expect(marks(EditorState.create({ doc: "df = pdf", extensions: editors.extension("a") }))).toHaveLength(2);
  });

  it("finds the text node and the offset of each end of a match", () => {
    // "abc", an empty node, "defg", "hi": as the text nodes of highlighted code.
    const found = locate([3, 0, 4, 2], [{ from: 0, to: 3 }, { from: 3, to: 5 }, { from: 6, to: 9 }]);
    expect(found).toEqual([
      { start: [0, 0], end: [0, 3] },
      { start: [2, 0], end: [2, 2] },
      { start: [2, 3], end: [3, 2] },
    ]);
  });
});

describe("the find bar", () => {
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

  function render(ui: UiState): string {
    const client = new NotebookClient("ws://test/ws", () => {
      throw new Error("the render tests never connect");
    });
    const state = reduce(null, makeSnapshot([makeCell("a", { source: "df = 1" })]));
    return renderToString(
      <ClientProvider client={client}>
        <UiActionsContext value={ACTIONS}>
          <FindBar ref={{ current: null }} state={state} drafts={{}} ui={ui} active onClose={() => {}} />
        </UiActionsContext>
      </ClientProvider>,
    );
  }

  it("is on the page only while it is open", () => {
    expect(render(INITIAL_UI)).toBe("");
    expect(reduceUi(INITIAL_UI, { type: "find", open: true }).find).toBe(true);
  });

  it("has the search field, the three options and both directions; the replace row waits for its toggle", () => {
    const html = render({ ...INITIAL_UI, find: true });
    expect(html).toContain('role="search"');
    expect(html).toContain('aria-label="Find"');
    for (const option of ["Match case", "Whole word", "Regular expression"]) {
      expect(html).toContain(`aria-pressed="false" aria-label="${option}"`);
    }
    expect(html).toContain('aria-label="Previous match"');
    expect(html).toContain('aria-label="Next match"');
    expect(html).toContain('aria-expanded="false" aria-label="Replace"');
    expect(html).not.toContain("Replace with");
  });

  it("opens with Cmd+F everywhere and with f in command mode, through one command", () => {
    const key = { key: "f", shift: false, mod: false, alt: false, selection: false };
    expect(globalKey({ ...key, mod: true })).toBe("view.find");
    expect(globalKey({ ...key, key: "F", mod: true, shift: true })).toBeNull();
    expect(commandKey(key, null)).toEqual({ command: "view.find", pending: null });
    expect(COMMANDS.find((command) => command.id === "view.find")?.keys).toBe("⌘F");
  });
});
