/**
 * The changes of a file that is not a notebook against a commit, line by line. The server compares the
 * file on disk with its committed text (quire.git_diff); here are its answer and what the window makes
 * of it. No DOM.
 */

import { type DiffLine, diffLines } from "../lib/diff";
import { isNotebookPath } from "../shell/fileKinds";
import { call } from "./api";
import type { GitView } from "./store";
import type { FileStatus, NotARepository } from "./types";

/** "changed", "new" and "deleted" have hunks (unless the file is empty); the others never have any. */
export type FileDiffState = "changed" | "same" | "new" | "deleted" | "endings" | "binary" | "large";

/** A run of changed lines with the unchanged lines around it. */
export interface Hunk {
  /** The number of its first line in the commit, from 1. */
  old_start: number;
  /** The number of its first line on disk, from 1. */
  new_start: number;
  lines: DiffLine[];
}

/** GET /api/git/diff?path=&ref=&old= */
export interface FileDiff {
  repo: true;
  ref: string;
  state: FileDiffState;
  hunks: Hunk[];
  added: number;
  removed: number;
  /** Lines of the file in the commit. */
  old_lines: number;
  /** Lines of the file on disk. */
  new_lines: number;
}

/** The file `path` on disk against `ref`. `old` is where a renamed file was in that commit. */
export function readFileDiff(path: string, old: string | null, ref = "HEAD"): Promise<FileDiff | NotARepository> {
  const query = `path=${encodeURIComponent(path)}&ref=${encodeURIComponent(ref)}`;
  return call(`/api/git/diff?${query}${old === null ? "" : `&old=${encodeURIComponent(old)}`}`, `read the changes of ${path}`);
}

/** A piece of a changed line. `changed`: the line on the other side of the change does not have it. */
export interface LinePart {
  text: string;
  changed: boolean;
}

/** Two lines with more pairs of words than this (after their common start and end) are not compared. */
const MAX_WORD_PAIRS = 250_000;
/** A run of spaces, a word, or one other character. */
const WORDS = /\s+|[\p{L}\p{N}_]+|[^\s\p{L}\p{N}_]/gu;

function joined(parts: LinePart[]): LinePart[] {
  const out: LinePart[] = [];
  for (const part of parts) {
    const last = out.at(-1);
    if (last !== undefined && last.changed === part.changed) last.text += part.text;
    else out.push({ ...part });
  }
  return out;
}

/**
 * A removed line and the line that replaces it, each in pieces: the words the other one does not have
 * are `changed`. Null when that would not help: the lines share less than half of the words of the
 * shorter one, or are too long to compare.
 */
export function wordChanges(before: string, after: string): { before: LinePart[]; after: LinePart[] } | null {
  const a = before.match(WORDS) ?? [];
  const b = after.match(WORDS) ?? [];
  let start = 0;
  while (start < a.length && start < b.length && a[start] === b[start]) start++;
  let end = 0;
  while (end < a.length - start && end < b.length - start && a[a.length - 1 - end] === b[b.length - 1 - end]) end++;
  const midA = a.slice(start, a.length - end);
  const midB = b.slice(start, b.length - end);
  if (midA.length * midB.length > MAX_WORD_PAIRS) return null;
  // No word holds a newline, so the words of a line can go through the line diff, one word a line.
  const middle: DiffLine[] =
    midA.length === 0 ? midB.map((text) => ({ kind: "add", text }))
    : midB.length === 0 ? midA.map((text) => ({ kind: "del", text }))
    : diffLines(midA.join("\n"), midB.join("\n"));

  const words = (tokens: readonly string[]) => tokens.filter((token) => token.trim() !== "").length;
  const shared = words(a.slice(0, start)) + words(a.slice(a.length - end)) + words(middle.filter((part) => part.kind === "same").map((part) => part.text));
  if (shared === 0 || shared * 2 < Math.min(words(a), words(b))) return null;

  const same = (text: string): LinePart => ({ text, changed: false });
  const side = (other: DiffLine["kind"]): LinePart[] =>
    joined([
      ...a.slice(0, start).map(same),
      ...middle.filter((part) => part.kind !== other).map((part) => ({ text: part.text, changed: part.kind !== "same" })),
      ...a.slice(a.length - end).map(same),
    ]);
  return { before: side("add"), after: side("del") };
}

/** The pieces of each line of a hunk that is half of a pair, null for the others. In a run of removed
 * lines with added lines right after it, the first removed line pairs with the first added one, and so on. */
function pairedParts(lines: readonly DiffLine[]): (LinePart[] | null)[] {
  const parts = new Array<LinePart[] | null>(lines.length).fill(null);
  let index = 0;
  while (index < lines.length) {
    if (lines[index]!.kind !== "del") {
      index++;
      continue;
    }
    let added = index;
    while (added < lines.length && lines[added]!.kind === "del") added++;
    let end = added;
    while (end < lines.length && lines[end]!.kind === "add") end++;
    for (let pair = 0; pair < Math.min(added - index, end - added); pair++) {
      const words = wordChanges(lines[index + pair]!.text, lines[added + pair]!.text);
      if (words === null) continue;
      parts[index + pair] = words.before;
      parts[added + pair] = words.after;
    }
    index = end;
  }
  return parts;
}

/** A line of a hunk with its number on each side; null on the side that does not have it. */
export interface NumberedLine extends DiffLine {
  old: number | null;
  now: number | null;
  /** The line in pieces, when it is a changed line that has its other side beside it. */
  parts: LinePart[] | null;
}

export function numbered(hunk: Hunk): NumberedLine[] {
  const parts = pairedParts(hunk.lines);
  let old = hunk.old_start;
  let now = hunk.new_start;
  return hunk.lines.map((line, index) => ({
    ...line,
    old: line.kind === "add" ? null : old++,
    now: line.kind === "del" ? null : now++,
    parts: parts[index]!,
  }));
}

/** The hunks to show, and the unchanged lines that are left out before each one and after the last. */
export interface Shown {
  parts: { skipped: number; lines: NumberedLine[] }[];
  /** Unchanged lines after the last hunk. */
  rest: number;
  /** Lines of the hunks that are not shown: the window draws `limit` lines at most. */
  cut: number;
}

export function shownOf(diff: FileDiff, limit: number): Shown {
  const parts: Shown["parts"] = [];
  let next = 1; // the first line of the commit that no hunk before has
  let room = limit;
  let cut = 0;
  for (const hunk of diff.hunks) {
    const lines = numbered(hunk);
    if (room > 0) parts.push({ skipped: hunk.old_start - next, lines: lines.slice(0, room) });
    cut += Math.max(0, lines.length - room);
    room = Math.max(0, room - lines.length);
    next = hunk.old_start + lines.filter((line) => line.kind !== "add").length;
  }
  return { parts, rest: diff.hunks.length === 0 ? 0 : diff.old_lines - next + 1, cut };
}

/** What to say about the comparison as a whole; null when the lines say it all. */
export function noteOf(diff: FileDiff): string | null {
  const empty = diff.hunks.length === 0 ? " It is empty." : "";
  switch (diff.state) {
    case "changed":
      return null;
    case "same":
      return `No change since ${diff.ref}.`;
    case "new":
      return `This file is not in ${diff.ref} yet: every line is new.${empty}`;
    case "deleted":
      return `This file is deleted: every line of ${diff.ref} is removed.${empty}`;
    case "endings":
      return "Only the line endings or the newline at the end of the file changed.";
    case "binary":
      return "Not a text file: its lines cannot be compared.";
    case "large":
      return "Too large to compare here: more than 2 MB or 20,000 lines.";
  }
}

/** The file as Git lists it now, when it has a change: in the repository of the Git tab, or of the served folder. */
export function changedFile(view: GitView, path: string): FileStatus | null {
  for (const listing of [view.changes, view.status]) {
    const found = listing !== null && listing.repo ? listing.files.find((file) => file.path === path) : undefined;
    if (found !== undefined) return found;
  }
  return null;
}

/** A row of the Git tab can show its changes, unless there is nothing to compare: a folder, or a
 * notebook that is gone (a notebook's changes are shown cell by cell, from its open tab). */
export function canShowChanges(file: FileStatus): boolean {
  return !file.path.endsWith("/") && !(file.status === "deleted" && isNotebookPath(file.path));
}
