import { describe, expect, it } from "vitest";
import type { DiffLine } from "../lib/diff";
import { type FileDiff, canShowChanges, changedFile, noteOf, numbered, shownOf } from "./fileChanges";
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
