/**
 * The Git state of the served folder, for the window: the branch and the changed files, and the notebook
 * whose changes are on show. Read again when the sidebar lists the files again and when a notebook is
 * saved; there is no timer.
 */

import { readStatus } from "./api";
import type { Change, GitStatus, NotARepository } from "./types";

export interface GitView {
  /** null until the first answer. */
  status: GitStatus | NotARepository | null;
  /** Why the status could not be read. */
  problem: string | null;
  /** The notebook whose changes against HEAD are on show, or null. */
  diff: string | null;
}

export class GitStore {
  private view: GitView = { status: null, problem: null, diff: null };
  private readonly listeners = new Set<() => void>();
  private reading: Promise<void> | null = null;
  private again = false;

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  getView = (): GitView => this.view;

  private publish(change: Partial<GitView>): void {
    this.view = { ...this.view, ...change };
    for (const listener of this.listeners) listener();
  }

  /** Reads the status again. Calls that come while one read runs make one more read after it, not one each. */
  refresh(): Promise<void> {
    if (this.reading !== null) {
      this.again = true;
      return this.reading;
    }
    this.reading = (async () => {
      do {
        this.again = false;
        try {
          this.publish({ status: await readStatus(), problem: null });
        } catch (error) {
          this.publish({ problem: error instanceof Error ? error.message : String(error) });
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
