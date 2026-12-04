/** The files of the served folder as a tree. Pure: the loaded folders go in, the rows to show come out. */

import type { FolderEntry } from "../protocol/types";

export interface TreeRow {
  entry: FolderEntry;
  /** 0 for the entries of the root. */
  depth: number;
  /** A folder that shows its entries. */
  open: boolean;
  /** An open folder whose entries have not come yet. */
  loading: boolean;
}

/**
 * The rows of the tree, top to bottom: the root's entries, and under each open folder its own, as the
 * server listed them (folders first). `folders`: the entries of each folder loaded so far, by path.
 */
export function treeRows(folders: ReadonlyMap<string, readonly FolderEntry[]>, expanded: ReadonlySet<string>): TreeRow[] {
  const rows: TreeRow[] = [];
  const add = (folder: string, depth: number) => {
    for (const entry of folders.get(folder) ?? []) {
      const open = entry.kind === "folder" && expanded.has(entry.path);
      rows.push({ entry, depth, open, loading: open && !folders.has(entry.path) });
      if (open) add(entry.path, depth + 1);
    }
  };
  add("", 0);
  return rows;
}

/** The folder a path is in: "" for the root. */
export function folderOf(path: string): string {
  const cut = path.lastIndexOf("/");
  return cut === -1 ? "" : path.slice(0, cut);
}

/** The folders from the root down to the one that holds `path`: "", "a", "a/b" for "a/b/c.ipynb". */
export function foldersAbove(path: string): string[] {
  const parts = path.split("/").slice(0, -1);
  return ["", ...parts.map((_, index) => parts.slice(0, index + 1).join("/"))];
}

/** The path of a new notebook named `name` in `folder`: ".ipynb" is added when it is not there. */
export function newNotebookPath(folder: string, name: string): string {
  const trimmed = name.trim();
  const file = trimmed.endsWith(".ipynb") ? trimmed : `${trimmed}.ipynb`;
  return folder === "" ? file : `${folder}/${file}`;
}
