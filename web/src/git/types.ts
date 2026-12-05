/** The answers of the Git routes (quire.git_api, quire.git). Outside a repository each one is { repo: false }. */

import type { Cell } from "../protocol/types";

export interface NotARepository {
  repo: false;
}

export type Change = "modified" | "added" | "deleted" | "renamed" | "untracked" | "conflicted";

export interface FileStatus {
  /** Relative to the served folder. An untracked folder ends with "/" and covers everything in it. */
  path: string;
  status: Change;
  /** Where a renamed file was, when that is inside the served folder. */
  old_path: string | null;
}

/** GET /api/git/status */
export interface GitStatus {
  repo: true;
  /** null when HEAD is detached. */
  branch: string | null;
  /** The commit HEAD names; null before the first commit. */
  commit: string | null;
  files: FileStatus[];
}

/** GET /api/git/notebook?path=&ref= */
export interface CommittedNotebook {
  repo: true;
  ref: string;
  /** null: the notebook is not in that commit. */
  cells: Cell[] | null;
  /** Quire's clean filter applies to the notebook: its commits have no outputs. */
  strips_outputs: boolean;
}

/** GET and PUT /api/git/filter */
export interface FilterState {
  repo: true;
  on: boolean;
  /** The clean command in the repository's local config now, if any. */
  clean: string | null;
  /** The attributes line is in the attributes file now. */
  attributes: boolean;
  /** What turning it on writes. */
  command: string;
  config_key: string;
  /** The repository's local config file, where the command goes. */
  config_path: string;
  attributes_path: string;
  attributes_line: string;
  /** The repository: the filter applies to all its notebooks. */
  toplevel: string;
}
