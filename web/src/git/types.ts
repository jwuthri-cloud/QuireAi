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
  /** It has a change in the index: the next commit takes that change. */
  staged: boolean;
  /** It has a change that is not in the index: an edit since it was staged, or it was never staged. */
  unstaged: boolean;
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

/** GET /api/git/changes?path= and POST /api/git/stage: the repository that holds a path. */
export interface Changes {
  repo: true;
  /** The repository's folder. */
  toplevel: string;
  /** That folder as the page names it, when it is inside the served folder: "" or "a/b/". */
  folder: string;
  /** null when HEAD is detached. */
  branch: string | null;
  /** The commit HEAD names; null before the first commit. */
  commit: string | null;
  /** "Name <email>", as git would sign a commit made now; null when it has neither. */
  author: string | null;
  /** Every changed or untracked file of the repository that the page can name. */
  files: FileStatus[];
  /** Staged files outside the served folder: a commit takes them too. */
  staged_outside: number;
  /** The agent that can write the commit message ("Claude", "Codex", "opencode"); null: none is connected. */
  writer: string | null;
}

/** POST /api/git/message */
export interface Written {
  repo: true;
  /** A commit message for what is staged. */
  message: string;
  /** The agent that wrote it. */
  agent: string;
}

/** POST /api/git/commit */
export interface Committed {
  repo: true;
  /** The short hash of the new commit; null when git made none (a hook said no, nothing is staged). */
  commit: string | null;
  /** What git and the hooks printed. */
  output: string;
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
