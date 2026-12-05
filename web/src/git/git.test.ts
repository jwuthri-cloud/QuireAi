import { describe, expect, it, vi } from "vitest";
import type { Cell, CellKind } from "../protocol/types";
import { likeness, matchCells, movedPairs } from "./match";
import { cellsNow, notebookDiff } from "./model";
import { canOpen, canStage, commitLabel, headOf, listsOf, nameOf, pathsOf, pathsOfAll, writeTitle } from "./changes";
import { GitStore, changeOf, folderChanged } from "./store";
import type { Changes, FileStatus, GitStatus } from "./types";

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

function entry(path: string, status: FileStatus["status"], staged: boolean, unstaged: boolean, old: string | null = null): FileStatus {
  return { path, status, old_path: old, staged, unstaged };
}

function repository(files: FileStatus[], more: Partial<Changes> = {}): Changes {
  return {
    repo: true,
    toplevel: "/work/quire",
    folder: "quire/",
    branch: "main",
    commit: "0123456789abcdef",
    author: "Ada <ada@example.com>",
    files,
    staged_outside: 0,
    writer: "Claude",
    ...more,
  };
}

describe("the Git tab's repository", () => {
  it("is read only while the tab is on show, for the file on show; a click stages there, and commits there", async () => {
    const asked: { url: string; body: unknown }[] = [];
    let staged = false;
    const now = () => repository([entry("quire/a.ipynb", "modified", staged, !staged)]);
    vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
      const body = typeof init?.body === "string" ? (JSON.parse(init.body) as { staged?: boolean }) : null;
      asked.push({ url, body });
      if (url === "/api/git/status") return new Response(JSON.stringify({ repo: false }));
      if (url === "/api/git/commit") return new Response(JSON.stringify({ repo: true, commit: "def5678", output: "" }));
      if (url === "/api/git/stage") staged = body?.staged === true;
      return new Response(JSON.stringify(now()));
    });
    const urls = () => asked.map((call) => call.url);
    const store = new GitStore();
    await store.refresh();
    expect(urls()).toEqual(["/api/git/status"]);
    expect(store.getView().changes).toBeNull();

    store.watch("quire/nb/a.ipynb");
    await store.refresh();
    expect(urls()).toContain("/api/git/changes?path=quire%2Fnb%2Fa.ipynb");
    expect(store.getView().changes).toEqual(now());

    await store.stage(["quire/a.ipynb"], true);
    await store.refresh();
    const sent = asked.find((call) => call.url === "/api/git/stage");
    expect(sent?.body).toEqual({ path: "quire/nb/a.ipynb", paths: ["quire/a.ipynb"], staged: true });
    expect(listsOf((store.getView().changes as Changes).files).staged.map((file) => file.path)).toEqual(["quire/a.ipynb"]);

    expect(await store.commit("Fix the plot")).toEqual({ repo: true, commit: "def5678", output: "" });
    expect(asked.find((call) => call.url === "/api/git/commit")?.body).toEqual({ path: "quire/nb/a.ipynb", message: "Fix the plot" });

    store.unwatch();
    asked.length = 0;
    await store.refresh();
    await store.stage(["quire/a.ipynb"], false); // the tab is off the page: nothing to stage in
    expect(urls()).toEqual(["/api/git/status"]);
    vi.unstubAllGlobals();
  });

  it("has an agent write the message for the repository on show, and passes on why it could not", async () => {
    const asked: unknown[] = [];
    let answer = () => new Response(JSON.stringify({ repo: true, message: "Fix the plot", agent: "Claude" }));
    vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
      if (url !== "/api/git/message") return new Response(JSON.stringify(url === "/api/git/status" ? { repo: false } : repository([])));
      asked.push(JSON.parse(String(init?.body)));
      return answer();
    });
    const store = new GitStore();
    store.watch("quire/nb/a.ipynb");
    await store.refresh();
    expect(await store.message()).toEqual({ repo: true, message: "Fix the plot", agent: "Claude" });
    expect(asked).toEqual([{ path: "quire/nb/a.ipynb" }]);
    answer = () => new Response("Claude took longer than 120 s to write the message.", { status: 502 });
    await expect(store.message()).rejects.toThrow("Cannot write the commit message: 502 Claude took longer than 120 s to write the message.");
    vi.unstubAllGlobals();
  });

  it("says why a file could not be staged, and keeps the list it had", async () => {
    vi.stubGlobal("fetch", async (url: string) => {
      if (url === "/api/git/stage") return new Response("not a file of the repository", { status: 400 });
      return new Response(JSON.stringify(url === "/api/git/status" ? { repo: false } : repository([])));
    });
    const store = new GitStore();
    store.watch("");
    await store.refresh();
    await store.stage(["elsewhere/b.txt"], true);
    expect(store.getView().changesProblem).toBe("Cannot stage: 400 not a file of the repository");
    expect(store.getView().changes).toEqual(repository([]));
    vi.unstubAllGlobals();
  });
});

describe("what the Git tab lists", () => {
  const both = entry("quire/a.ipynb", "modified", true, true);
  const moved = entry("quire/new.py", "renamed", true, false, "quire/old.py");
  const conflict = entry("quire/c.txt", "conflicted", false, true);
  const fresh = entry("quire/data/", "untracked", false, true);
  const gone = entry("quire/sub/deep/gone.txt", "deleted", false, true);

  it("lists a file that was edited after it was staged in both lists", () => {
    const lists = listsOf([both, moved, conflict, fresh, gone]);
    expect(lists.staged).toEqual([both, moved]);
    expect(lists.unstaged).toEqual([both, conflict, fresh, gone]);
  });

  it("unstages a rename by both its names, and stages everything but a conflict", () => {
    expect(pathsOf(moved, false)).toEqual(["quire/new.py", "quire/old.py"]);
    expect(pathsOf(moved, true)).toEqual(["quire/new.py"]);
    expect(canStage(conflict)).toBe(false);
    expect(pathsOfAll([both, conflict, fresh], true)).toEqual(["quire/a.ipynb", "quire/data/"]);
    expect(pathsOfAll([both, moved], false)).toEqual(["quire/a.ipynb", "quire/new.py", "quire/old.py"]);
  });

  it("names a row by the file, with its folder in the repository beside it", () => {
    expect(nameOf("quire/a.ipynb", "quire/")).toEqual({ name: "a.ipynb", where: "" });
    expect(nameOf("quire/sub/deep/gone.txt", "quire/")).toEqual({ name: "gone.txt", where: "sub/deep" });
    expect(nameOf("quire/data/", "quire/")).toEqual({ name: "data/", where: "" });
    expect(nameOf("sub/new dir/", "")).toEqual({ name: "new dir/", where: "sub" });
    expect([both, fresh, gone].map(canOpen)).toEqual([true, false, false]);
  });

  it("names the repository by its folder and where HEAD is, and the button by what the commit takes", () => {
    expect(headOf(repository([]))).toEqual({ name: "quire", where: "main" });
    expect(headOf(repository([], { branch: null })).where).toBe("detached at 0123456");
    expect(headOf(repository([], { branch: null, commit: null })).where).toBe("no commit yet");
    expect([0, 1, 3].map(commitLabel)).toEqual(["Commit", "Commit 1 file", "Commit 3 files"]);
  });

  it("says on the write button which agent writes, or why none can", () => {
    expect(writeTitle("Codex", 2)).toBe("Write the message with Codex, from what is staged");
    expect(writeTitle("Claude", 0)).toBe("Stage a file first: the message is written from what is staged.");
    expect(writeTitle(null, 2)).toContain("No agent is connected.");
  });
});

describe("the marks of the files", () => {
  const status: GitStatus = {
    repo: true,
    branch: "main",
    commit: "abc",
    files: [
      { path: "a.ipynb", status: "modified", old_path: null, staged: false, unstaged: true },
      { path: "sub/deep/b.ipynb", status: "added", old_path: null, staged: true, unstaged: false },
      { path: "new folder/", status: "untracked", old_path: null, staged: false, unstaged: true },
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
