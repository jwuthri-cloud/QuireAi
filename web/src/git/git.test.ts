import { describe, expect, it, vi } from "vitest";
import type { Cell, CellKind } from "../protocol/types";
import { likeness, matchCells, movedPairs } from "./match";
import { cellsNow, notebookDiff } from "./model";
import { GitStore, changeOf, folderChanged } from "./store";
import type { GitStatus } from "./types";

function cell(id: string, source: string, more: Partial<Cell> & { kind?: CellKind } = {}): Cell {
  return {
    id,
    kind: "code",
    source,
    outputs: [],
    execution_count: null,
    metadata: {},
    attachments: null,
    rev: 0,
    out_rev: 0,
    ...more,
  };
}

const pairsOf = (head: Cell[], now: Cell[]) => matchCells(head, now).map((pair) => [pair.head, pair.now]);

describe("matching cells", () => {
  it("matches by id first, wherever the cell went", () => {
    const head = [cell("a", "1"), cell("b", "2"), cell("c", "3")];
    const now = [cell("c", "3 changed"), cell("a", "1"), cell("new", "4")];
    expect(pairsOf(head, now)).toEqual([
      [2, 0],
      [0, 1],
    ]);
  });

  it("aligns cells without common ids by source, then pairs alike cells of the same kind between anchors", () => {
    const head = [cell("h1", "import x"), cell("h2", "a = 1\nb = 2\nc = 3"), cell("h3", "# Title", { kind: "markdown" }), cell("h4", "gone")];
    const now = [cell("n1", "import x"), cell("n2", "a = 1\nb = 20\nc = 3"), cell("n3", "# Title", { kind: "markdown" }), cell("n4", "brand new")];
    expect(pairsOf(head, now)).toEqual([
      [0, 0],
      [1, 1],
      [2, 2],
    ]);
  });

  it("does not pair cells of another kind or with little in common", () => {
    const head = [cell("h1", "x = 1\ny = 2\nz", { kind: "markdown" }), cell("h2", "one\ntwo\nthree")];
    const now = [cell("n1", "x = 1\ny = 2"), cell("n2", "four\nfive\nsix")];
    expect(pairsOf(head, now)).toEqual([]);
  });

  it("pairs a cell of the same source that moved, also without a common id", () => {
    const head = [cell("h1", "first"), cell("h2", "second"), cell("h3", "third")];
    const now = [cell("n3", "third"), cell("n1", "first"), cell("n2", "second")];
    const pairs = matchCells(head, now);
    expect(pairs.map((pair) => [pair.head, pair.now])).toEqual([
      [2, 0],
      [0, 1],
      [1, 2],
    ]);
    expect([...movedPairs(pairs)].map((pair) => pair.head)).toEqual([2]);
  });

  it("ignores ids that repeat on one side", () => {
    const head = [cell("same", "first"), cell("same", "second")];
    const now = [cell("same", "second"), cell("other", "first")];
    expect(pairsOf(head, now)).toEqual([
      [1, 0],
      [0, 1],
    ]);
  });

  it("measures likeness by common lines", () => {
    expect(likeness("a\nb", "a\nb")).toBe(1);
    expect(likeness("a\nb", "a\nc")).toBe(0.5);
    expect(likeness("a", "b")).toBe(0);
  });

  it("finds the moved cells: those out of the longest run that keeps the old order", () => {
    const head = ["a", "b", "c", "d"].map((id) => cell(id, id));
    const now = ["b", "c", "a", "d"].map((id) => cell(id, id));
    const pairs = matchCells(head, now);
    expect([...movedPairs(pairs)].map((pair) => head[pair.head]!.id)).toEqual(["a"]);
    expect(movedPairs(matchCells(head, head)).size).toBe(0);
  });
});

describe("the notebook diff", () => {
  it("gives every kind of change, in the order of the notebook now, with counts", () => {
    const head = [
      cell("a", "x = 1"),
      cell("gone", "old"),
      cell("b", "y = 2\nz = 3"),
      cell("c", "text", { kind: "markdown" }),
      cell("d", "same"),
      cell("e", "meta", { metadata: { tags: ["one"], execution: { start: 1 } } }),
      cell("f", "run", { outputs: [{ output_type: "stream", name: "stdout", text: "1" }], execution_count: 1 }),
    ];
    const now = [
      cell("d", "same"),
      cell("a", "x = 1"),
      cell("b", "y = 2\nz = 30"),
      cell("c", "text"),
      cell("new", "added"),
      cell("e", "meta", { metadata: { tags: ["two"], execution: { start: 2 } } }),
      cell("f", "run", { outputs: [{ output_type: "stream", name: "stdout", text: "2" }], execution_count: 2 }),
    ];
    const { rows, counts } = notebookDiff(head, now, false);
    const summary = rows.map((row) => [
      (row.now ?? row.head)!.id,
      row.change,
      row.moved,
      row.kindChanged,
      row.metadataChanged,
      row.outputsChanged,
    ]);
    expect(summary).toEqual([
      ["d", "same", true, false, false, false],
      ["a", "same", false, false, false, false],
      ["gone", "removed", false, false, false, false],
      ["b", "changed", false, false, false, false],
      ["c", "changed", false, true, false, false],
      ["new", "added", false, false, false, false],
      ["e", "changed", false, false, true, false],
      ["f", "changed", false, false, false, true],
    ]);
    expect(rows[3]!.source!.map((line) => [line.kind, line.text])).toEqual([
      ["same", "y = 2"],
      ["del", "z = 3"],
      ["add", "z = 30"],
    ]);
    expect(counts).toEqual({ added: 1, removed: 1, changed: 4, moved: 1, same: 1 });
  });

  it("does not compare outputs when the commits have none, and ignores run metadata", () => {
    const head = [cell("a", "x", { metadata: { execution: { start: 1 } } })];
    const now = [cell("a", "x", { outputs: [{ output_type: "stream", name: "stdout", text: "1" }], execution_count: 4 })];
    expect(notebookDiff(head, now, true).counts).toEqual({ added: 0, removed: 0, changed: 0, moved: 0, same: 1 });
    expect(notebookDiff(head, now, false).rows[0]!.outputsChanged).toBe(true);
  });

  it("puts removed cells at the top when nothing above them is left, and counts a new notebook as all added", () => {
    const rows = notebookDiff([cell("x", "first"), cell("a", "kept")], [cell("a", "kept")], false).rows;
    expect(rows.map((row) => row.change)).toEqual(["removed", "same"]);
    expect(notebookDiff([], [cell("a", "1"), cell("b", "2")], false).counts.added).toBe(2);
  });

  it("uses the text typed in the editor, not only what the server has", () => {
    const now = cellsNow([cell("a", "saved"), cell("b", "b")], { a: "typed" });
    expect(now.map((item) => item.source)).toEqual(["typed", "b"]);
    expect(notebookDiff([cell("a", "saved")], now.slice(0, 1), false).rows[0]!.change).toBe("changed");
  });
});

describe("the Git store", () => {
  it("reads once more after a read, however many refreshes came meanwhile, and shows a failure", async () => {
    let calls = 0;
    const answers: unknown[] = [{ repo: false }, { repo: true, branch: "main", commit: null, files: [] }];
    vi.stubGlobal("fetch", async () => {
      const body = answers[Math.min(calls++, answers.length - 1)];
      return new Response(JSON.stringify(body), { status: 200 });
    });
    const store = new GitStore();
    const first = store.refresh();
    void store.refresh();
    void store.refresh();
    await first;
    expect(calls).toBe(2);
    expect(store.getView().status).toEqual(answers[1]);

    vi.stubGlobal("fetch", async () => new Response("git status failed: boom", { status: 500 }));
    await store.refresh();
    expect(store.getView().problem).toBe("Cannot read the Git status: 500 git status failed: boom");
    vi.unstubAllGlobals();
  });
});

describe("the marks of the files", () => {
  const status: GitStatus = {
    repo: true,
    branch: "main",
    commit: "abc",
    files: [
      { path: "a.ipynb", status: "modified", old_path: null },
      { path: "sub/deep/b.ipynb", status: "added", old_path: null },
      { path: "new folder/", status: "untracked", old_path: null },
    ],
  };

  it("marks a file by its own entry or by the untracked folder that holds it", () => {
    expect(changeOf(status, "a.ipynb")).toBe("modified");
    expect(changeOf(status, "new folder/x.ipynb")).toBe("untracked");
    expect(changeOf(status, "sub/c.ipynb")).toBeNull();
  });

  it("marks a folder that holds a change, or that is untracked", () => {
    expect(folderChanged(status, "sub")).toBe(true);
    expect(folderChanged(status, "sub/deep")).toBe(true);
    expect(folderChanged(status, "new folder")).toBe(true);
    expect(folderChanged(status, "new folder/inner")).toBe(true);
    expect(folderChanged(status, "su")).toBe(false);
  });
});
