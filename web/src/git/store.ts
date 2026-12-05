/**
 * The Git state for the window. Two parts: the served folder's own status (the branch line and the marks
 * in the files), and, while the Git tab is on show, the repository that holds the open file with what a
 * commit there would take. Both are read again when the sidebar lists the files again, when a notebook
 * is saved and when the window gets the focus back; there is no timer.
 */

import { readChanges, readStatus, writeCommit, writeMessage, writeStage } from "./api";
import type { Change, Changes, Committed, GitStatus, NotARepository, Written } from "./types";

export interface GitView {
  /** null until the first answer. */
  status: GitStatus | NotARepository | null;
  /** Why the status could not be read. */
  problem: string | null;
  /** The notebook whose changes against HEAD are on show, or null. */
  diff: string | null;
  /** The repository the Git tab shows; null until its first answer. */
  changes: Changes | NotARepository | null;
  /** Why the changes could not be read, or why a file could not be staged. */
  changesProblem: string | null;
}

function reason(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/** A read that never throws: its answer, or why there is none. */
async function settled<T>(read: Promise<T>): Promise<{ value: T } | { problem: string }> {
  try {
    return { value: await read };
  } catch (error) {
    return { problem: reason(error) };
  }
}

export class GitStore {
  private view: GitView = { status: null, problem: null, diff: null, changes: null, changesProblem: null };
  private readonly listeners = new Set<() => void>();
  private reading: Promise<void> | null = null;
  private again = false;
  /** The file whose repository the Git tab shows ("": the served folder); null while the tab is not on show. */
  private watched: string | null = null;
  /** The commit message being typed. Kept here so that it outlives the tab that shows it; not part of the view. */
  draft = "";

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  getView = (): GitView => this.view;

  private publish(change: Partial<GitView>): void {
    this.view = { ...this.view, ...change };
    for (const listener of this.listeners) listener();
  }

  /** Reads the Git state again. Calls that come while one read runs make one more read after it, not one each. */
  refresh(): Promise<void> {
    if (this.reading !== null) {
      this.again = true;
      return this.reading;
    }
    this.reading = (async () => {
      do {
        this.again = false;
        const watched = this.watched;
        const [status, changes] = await Promise.all([
          settled(readStatus()),
          watched === null ? null : settled(readChanges(watched)),
        ]);
        this.publish("value" in status ? { status: status.value, problem: null } : { problem: status.problem });
        // The tab went to another file while this read ran: its answer is for the old one.
        if (changes !== null && this.watched === watched) {
          this.publish("value" in changes ? { changes: changes.value, changesProblem: null } : { changesProblem: changes.problem });
        }
      } while (this.again);
      this.reading = null;
    })();
    return this.reading;
  }

  showDiff(path: string): void {
    this.publish({ diff: path });
  }

  closeDiff(): void {
    if (this.view.diff !== null) this.publish({ diff: null });
  }

  /** The Git tab is on show for the file `path` ("" when no file is open): read the repository that holds it. */
  watch(path: string): void {
    this.watched = path;
    void this.refresh();
  }

  /** The Git tab is off the page: its repository is no longer read. What it showed last stays. */
  unwatch(): void {
    this.watched = null;
  }

  /** Puts files into the next commit of the repository on show, or takes them out of it. */
  async stage(paths: string[], staged: boolean): Promise<void> {
    const watched = this.watched;
    if (watched === null || paths.length === 0) return;
    const done = await settled(writeStage(watched, paths, staged));
    if ("problem" in done) {
      this.publish({ changesProblem: done.problem }); // it stays on show until the next read that works
      return;
    }
    if (this.watched === watched) this.publish({ changes: done.value, changesProblem: null });
    void this.refresh(); // the marks in the files follow
  }

  /** Has a connected agent write a message for what is staged in the repository on show. Throws with the reason when it could not. */
  message(): Promise<Written | NotARepository> {
    return writeMessage(this.watched ?? "");
  }

  /** Commits what is staged in the repository on show. Throws when the server could not run git at all. */
  async commit(message: string): Promise<Committed | NotARepository> {
    const done = await writeCommit(this.watched ?? "", message);
    await this.refresh();
    return done;
  }
}

/** The change of a file: its own entry, or the untracked folder that holds it. */
export function changeOf(status: GitStatus, path: string): Change | null {
  for (const file of status.files) {
    if (file.path === path) return file.status;
    if (file.path.endsWith("/") && path.startsWith(file.path)) return file.status;
  }
  return null;
}

/** Something under the folder changed, or the folder is untracked. */
export function folderChanged(status: GitStatus, folder: string): boolean {
  const inside = `${folder}/`;
  return status.files.some((file) => file.path.startsWith(inside) || (file.path.endsWith("/") && inside.startsWith(file.path)));
}

export const CHANGE_LETTER: Record<Change, string> = {
  modified: "M",
  added: "A",
  deleted: "D",
  renamed: "R",
  untracked: "U",
  conflicted: "C",
};

export const CHANGE_TEXT: Record<Change, string> = {
  modified: "Changed since the last commit",
  added: "Added to the next commit",
  deleted: "Deleted since the last commit",
  renamed: "Renamed since the last commit",
  untracked: "Not in Git yet",
  conflicted: "In a merge conflict",
};
