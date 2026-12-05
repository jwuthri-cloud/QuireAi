/** What the Git tab lists, worked out from the changes of a repository. No DOM, no network. */

import type { Changes, FileStatus } from "./types";

export interface Lists {
  /** The files the next commit takes. */
  staged: FileStatus[];
  /** The files with a change the next commit leaves. A file edited after it was staged is in both lists. */
  unstaged: FileStatus[];
}

export function listsOf(files: FileStatus[]): Lists {
  return { staged: files.filter((file) => file.staged), unstaged: files.filter((file) => file.unstaged) };
}

/** A file in a merge conflict is resolved by hand first: staging it would call the conflict solved. */
export function canStage(file: FileStatus): boolean {
  return file.status !== "conflicted";
}

/** The paths to send for one file. A staged rename is two entries of the index: the new name and the old. */
export function pathsOf(file: FileStatus, staged: boolean): string[] {
  return staged || file.old_path === null ? [file.path] : [file.path, file.old_path];
}

/** The paths to send for a whole list. */
export function pathsOfAll(files: FileStatus[], staged: boolean): string[] {
  return files.filter((file) => !staged || canStage(file)).flatMap((file) => pathsOf(file, staged));
}

/** A file as a row names it: its name, and its folder in the repository ("" at the top). */
export function nameOf(path: string, folder: string): { name: string; where: string } {
  const local = path.startsWith(folder) ? path.slice(folder.length) : path;
  const trimmed = local.endsWith("/") ? local.slice(0, -1) : local;
  const cut = trimmed.lastIndexOf("/");
  const name = trimmed.slice(cut + 1) + (local.endsWith("/") ? "/" : "");
  return { name, where: cut === -1 ? "" : trimmed.slice(0, cut) };
}

/** A row opens in a tab, unless there is nothing to open: a file that is gone, or a folder. */
export function canOpen(file: FileStatus): boolean {
  return file.status !== "deleted" && !file.path.endsWith("/");
}

/** The repository as the tab's first line names it: its folder's name, and where HEAD is. */
export function headOf(changes: Changes): { name: string; where: string } {
  const parts = changes.toplevel.split("/").filter((part) => part !== "");
  const where = changes.branch ?? (changes.commit === null ? "no commit yet" : `detached at ${changes.commit.slice(0, 7)}`);
  return { name: parts[parts.length - 1] ?? changes.toplevel, where };
}

/** What the button that has an agent write the message says on hover: what it does, or why it cannot. */
export function writeTitle(writer: string | null, staged: number): string {
  if (writer === null) return "No agent is connected. Sign in to Claude Code, Codex or opencode to have the message written.";
  if (staged === 0) return "Stage a file first: the message is written from what is staged.";
  return `Write the message with ${writer}, from what is staged`;
}

/** What the commit button says. */
export function commitLabel(staged: number): string {
  return staged === 0 ? "Commit" : `Commit ${staged} ${staged === 1 ? "file" : "files"}`;
}
