import { describe, expect, it } from "vitest";
import type { DiffLine } from "../lib/diff";
import { type FileDiff, canShowChanges, changedFile, noteOf, numbered, shownOf, wordChanges } from "./fileChanges";
import type { GitView } from "./store";
import type { FileStatus } from "./types";

const line = (kind: DiffLine["kind"], text: string): DiffLine => ({ kind, text });

function diffOf(more: Partial<FileDiff>): FileDiff {
  return { repo: true, ref: "HEAD", state: "changed", hunks: [], added: 0, removed: 0, old_lines: 0, new_lines: 0, ...more };
}

function status(path: string, more: Partial<FileStatus> = {}): FileStatus {
  return { path, status: "modified", old_path: null, staged: false, unstaged: true, ...more };
}

const TWO_HUNKS = diffOf({
  hunks: [
    { old_start: 4, new_start: 4, lines: [line("same", "a"), line("del", "b"), line("add", "B"), line("add", "B2"), line("same", "c")] },
    { old_start: 20, new_start: 21, lines: [line("same", "x"), line("del", "y")] },
  ],
  added: 2,
  removed: 2,
  old_lines: 30,
  new_lines: 30,
});

describe("the changes of a file", () => {
  it("numbers each line on the side that has it", () => {
    expect(numbered(TWO_HUNKS.hunks[0]!).map((row) => [row.old, row.now, row.text])).toEqual([
      [4, 4, "a"],
      [5, null, "b"],
      [null, 5, "B"],
      [null, 6, "B2"],
      [6, 7, "c"],
    ]);
  });

  it("marks the words that differ between a removed line and the line that replaces it", () => {
    expect(wordChanges("Second finding.", "Second finding, now with a number: 0.82.")).toEqual({
      before: [{ text: "Second finding.", changed: false }],
      after: [
        { text: "Second finding", changed: false },
        { text: ", now with a number: 0.82", changed: true },
        { text: ".", changed: false },
      ],
    });
    expect(wordChanges("    return x + 12", "    return 2 * x + 12")).toEqual({
      before: [{ text: "    return x + 12", changed: false }],
      after: [
        { text: "    return ", changed: false },
        { text: "2 * ", changed: true },
        { text: "x + 12", changed: false },
      ],
    });
    expect(wordChanges("  x = 1", "    x = 1")?.after[0]).toEqual({ text: "    ", changed: true });
    // Too little in common: the two lines are shown whole.
    expect(wordChanges("alpha beta gamma", "one two three four")).toBeNull();
    expect(wordChanges("a b c d e f", "a x y z u v w")).toBeNull();
    // A long line is compared too, as long as most of it is the same.
    const long = Array.from({ length: 2000 }, (_, n) => `word${n}`).join(" ");
    const after = wordChanges(long, long.replace("word1000", "changed"))!.after;
    expect(after.filter((part) => part.changed).map((part) => part.text)).toEqual(["changed"]);
  });

  it("pairs removed lines with the added lines right after them, in order", () => {
    const hunk = {
      old_start: 1,
      new_start: 1,
      lines: [line("del", "a = 1"), line("del", "b = 2"), line("add", "a = 10"), line("add", "b = 20"), line("add", "c = 3"), line("same", "end")],
    };
    const rows = numbered(hunk);
    expect(rows.map((row) => row.parts?.find((part) => part.changed)?.text ?? null)).toEqual(["1", "2", "10", "20", null, null]);
    expect(numbered({ old_start: 1, new_start: 1, lines: [line("add", "only added")] })[0]!.parts).toBeNull();
  });

  it("counts the unchanged lines before each hunk and after the last", () => {
    const shown = shownOf(TWO_HUNKS, 100);
    expect(shown.parts.map((part) => [part.skipped, part.lines.length])).toEqual([
      [3, 5],
      [13, 2],
    ]);
    expect([shown.rest, shown.cut]).toEqual([9, 0]);
  });

  it("draws no more lines than the limit, and says how many it left out", () => {
    const shown = shownOf(TWO_HUNKS, 3);
    expect(shown.parts.map((part) => part.lines.length)).toEqual([3]);
    expect(shown.cut).toBe(4);
  });

  it("has a sentence for every state but changed lines", () => {
    expect(noteOf(TWO_HUNKS)).toBeNull();
    expect(noteOf(diffOf({ state: "same" }))).toBe("No change since HEAD.");
    expect(noteOf(diffOf({ state: "new" }))).toBe("This file is not in HEAD yet: every line is new. It is empty.");
    expect(noteOf(diffOf({ state: "deleted", hunks: TWO_HUNKS.hunks }))).toBe("This file is deleted: every line of HEAD is removed.");
    for (const state of ["endings", "binary", "large"] as const) expect(noteOf(diffOf({ state }))).not.toBeNull();
  });

  it("finds a changed file in the repository of the Git tab first, then in the served folder's", () => {
    const view: GitView = {
      status: { repo: true, branch: "main", commit: "abc", files: [status("a.py"), status("b.py")] },
      problem: null,
      diff: null,
      changes: {
        repo: true,
        toplevel: "/work/repo",
        folder: "repo/",
        branch: "main",
        commit: "abc",
        author: null,
        writer: null,
        files: [status("repo/new.py", { status: "renamed", old_path: "repo/old.py" }), status("a.py", { staged: true })],
        staged_outside: 0,
      },
      changesProblem: null,
    };
    expect(changedFile(view, "repo/new.py")?.old_path).toBe("repo/old.py");
    expect(changedFile(view, "a.py")?.staged).toBe(true);
    expect(changedFile(view, "b.py")?.path).toBe("b.py");
    expect(changedFile(view, "c.py")).toBeNull();
    expect(changedFile({ ...view, status: { repo: false }, changes: null }, "a.py")).toBeNull();
  });

  it("shows the changes of every row but a folder and a notebook that is gone", () => {
    expect(canShowChanges(status("a.py"))).toBe(true);
    expect(canShowChanges(status("gone.py", { status: "deleted" }))).toBe(true);
    expect(canShowChanges(status("a.ipynb"))).toBe(true);
    expect(canShowChanges(status("gone.ipynb", { status: "deleted" }))).toBe(false);
    expect(canShowChanges(status("data/", { status: "untracked" }))).toBe(false);
  });
});
