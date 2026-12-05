/**
 * The small Git parts of the window: the branch line at the top of the files, the mark on a changed file,
 * and the toolbar button that shows a notebook's changes. Outside a repository none of them is there.
 */

import "../styles/git.css";
import { GitBranch, GitCompare, PackageMinus } from "lucide-react";
import { useContext, useState, useSyncExternalStore } from "react";
import { commandById } from "../commands/commands";
import { useUiActions } from "../notebook/ui";
import { WorkspaceContext, useWorkspace } from "../shell/workspace";
import { OutputFilter } from "./OutputFilter";
import { CHANGE_LETTER, CHANGE_TEXT, type GitView } from "./store";
import type { Change } from "./types";

export function useGitView(): GitView {
  const { git } = useWorkspace();
  return useSyncExternalStore(git.subscribe, git.getView);
}

/** The branch, and the button that opens "Keep outputs out of Git". A failed read shows its reason. */
export function GitBar() {
  const { git } = useWorkspace();
  const { status, problem } = useGitView();
  const [filter, setFilter] = useState(false);
  if (problem !== null) {
    return (
      <p className="files-problem" role="alert">
        {problem}
      </p>
    );
  }
  if (status === null || !status.repo) return null;
  const where = status.branch ?? (status.commit === null ? "no commit yet" : `detached at ${status.commit.slice(0, 7)}`);
  const changed = status.files.length;
  return (
    <div className="git-bar">
      <GitBranch className="files-icon" aria-hidden="true" />
      <span className="git-branch" title={`Git branch: ${where}`}>
        {where}
      </span>
      {changed > 0 && (
        <span className="git-changed" title="Changed or untracked files under this folder">
          {changed} changed
        </span>
      )}
      <span className="grow" />
      <button className="icon-btn" title="Keep outputs out of Git…" aria-label="Keep outputs out of Git" onClick={() => setFilter(true)}>
        <PackageMinus />
      </button>
      {filter && <OutputFilter onClose={() => setFilter(false)} onChanged={() => void git.refresh()} />}
    </div>
  );
}

/** The change of a notebook, as a letter beside it; a click shows its changes against HEAD. */
export function GitMark({ path, change }: { path: string; change: Change }) {
  const workspace = useWorkspace();
  const text = `${CHANGE_TEXT[change]}: show the changes`;
  return (
    <button
      className={`git-mark git-mark--${change}`}
      title={text}
      aria-label={`${path}: ${text}`}
      onClick={() => {
        workspace.open(path);
        workspace.git.showDiff(path);
      }}
    >
      {CHANGE_LETTER[change]}
    </button>
  );
}

/** The change of a file that is not a notebook, as a letter beside it. Quire shows the changes of notebooks only. */
export function GitFileMark({ path, change }: { path: string; change: Change }) {
  return (
    <i className={`git-mark git-mark--${change}`} title={CHANGE_TEXT[change]} aria-label={`${path}: ${CHANGE_TEXT[change]}`} role="img">
      {CHANGE_LETTER[change]}
    </i>
  );
}

/** A folder that holds a change. */
export function GitFolderMark() {
  return <i className="git-folder-mark" title="Holds changed or untracked files" aria-label="Holds changed or untracked files" role="img" />;
}

const NO_STATUS = () => null;
const NO_CHANGES = () => () => {};

/**
 * The toolbar button for the command that shows the notebook's changes against HEAD. A toolbar outside
 * a window (no workspace, as in the tests of the toolbar) has no Git, so no button.
 */
export function GitDiffButton() {
  const actions = useUiActions();
  const git = useContext(WorkspaceContext)?.git;
  const read = git === undefined ? NO_STATUS : () => git.getView().status;
  const status = useSyncExternalStore(git?.subscribe ?? NO_CHANGES, read, read);
  if (status === null || !status.repo) return null;
  const { title } = commandById("git.diff");
  return (
    <button className="icon-btn tool-text" aria-label={title} title={title} onClick={() => actions.run("git.diff")}>
      <GitCompare />
      Changes
    </button>
  );
}
