/** The files of the served folder that the sidebar shows: the folders loaded so far, and which are open. */

import type { FolderEntry, FolderListing } from "../protocol/types";
import { foldersAbove } from "./tree";

export interface FilesView {
  /** The entries of each folder loaded so far, by path ("" is the root). */
  folders: ReadonlyMap<string, readonly FolderEntry[]>;
  /** The folders that show their entries. */
  expanded: ReadonlySet<string>;
  /** The folder a new notebook goes into: the one clicked last. */
  selected: string;
  /** Why a folder could not be listed, by path. */
  problems: ReadonlyMap<string, string>;
}

export function listingUrl(folder: string): string {
  return `/api/files?folder=${encodeURIComponent(folder)}`;
}

export class FilesStore {
  private view: FilesView;
  private readonly listeners = new Set<() => void>();

  constructor(root: FolderListing) {
    this.view = { folders: new Map([["", root.entries]]), expanded: new Set(), selected: "", problems: new Map() };
  }

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  getView = (): FilesView => this.view;

  private publish(change: Partial<FilesView>): void {
    this.view = { ...this.view, ...change };
    for (const listener of this.listeners) listener();
  }

  /** Lists a folder again. A folder that is gone leaves the tree; another failure is shown under the tree. */
  async load(folder: string): Promise<void> {
    let entries: readonly FolderEntry[] | null = null;
    let problem: string | null = null;
    try {
      const response = await fetch(listingUrl(folder));
      if (response.ok) entries = ((await response.json()) as FolderListing).entries;
      else if (response.status !== 404) problem = `Cannot list ${folder || "the folder"}: ${response.status} ${await response.text()}`;
    } catch (error) {
      problem = `Cannot reach the Quire server (${String(error)}).`;
    }
    // Changed only now, after the answer: other folders may have loaded meanwhile.
    const folders = new Map(this.view.folders);
    const problems = new Map(this.view.problems);
    const expanded = new Set(this.view.expanded);
    if (entries !== null) folders.set(folder, entries);
    else folders.delete(folder);
    if (problem !== null) problems.set(folder, problem);
    else problems.delete(folder);
    if (entries === null && problem === null) expanded.delete(folder); // the folder is gone
    this.publish({ folders, problems, expanded });
  }

  /** Lists every loaded folder again: files come and go, and kernels start and stop. */
  async refresh(): Promise<void> {
    await Promise.all([...this.view.folders.keys()].map((folder) => this.load(folder)));
  }

  /** Opens or closes a folder. Its entries are loaded when it first opens. */
  toggle(folder: string): void {
    const expanded = new Set(this.view.expanded);
    if (expanded.delete(folder)) {
      this.publish({ expanded });
      return;
    }
    expanded.add(folder);
    this.publish({ expanded });
    if (!this.view.folders.has(folder)) void this.load(folder);
  }

  select(folder: string): void {
    if (folder !== this.view.selected) this.publish({ selected: folder });
  }

  /** Loads the folders above each notebook, so that the tree can show it. */
  async loadAbove(paths: readonly string[]): Promise<void> {
    const wanted = new Set(paths.flatMap(foldersAbove));
    await Promise.all([...wanted].filter((folder) => !this.view.folders.has(folder)).map((folder) => this.load(folder)));
  }

  /** Opens the folders above a notebook. */
  reveal(path: string): void {
    this.publish({ expanded: new Set([...this.view.expanded, ...foldersAbove(path).slice(1)]) });
  }

  /** The notebook or file is listed in a loaded folder. */
  has(path: string): boolean {
    for (const entries of this.view.folders.values()) {
      if (entries.some((entry) => entry.path === path && entry.kind !== "folder")) return true;
    }
    return false;
  }
}
