/**
 * The Git view of the sidebar, for the repository that holds the open file: the files the next commit
 * takes and the ones it leaves, a click to move a file between the two, and the commit itself. The
 * served folder may hold several repositories, so the open file says which one.
 */

import "../styles/git.css";
import { GitBranch, Minus, Plus, RefreshCw } from "lucide-react";
import { type FormEvent, useEffect, useState } from "react";
import { isNotebookPath } from "../shell/fileKinds";
import { useWorkspace, useWorkspaceView } from "../shell/workspace";
import { useGitView } from "./GitParts";
import { canOpen, canStage, commitLabel, headOf, listsOf, nameOf, pathsOf, pathsOfAll } from "./changes";
import { CHANGE_LETTER, CHANGE_TEXT } from "./store";
import type { Changes, Committed, FileStatus } from "./types";

interface RowProps {
  file: FileStatus;
  folder: string;
  /** The row is in the list of staged files. */
  staged: boolean;
  busy: boolean;
  onMove(paths: string[], staged: boolean): void;
}

function Row({ file, folder, staged, busy, onMove }: RowProps) {
  const workspace = useWorkspace();
  const { name, where } = nameOf(file.path, folder);
  const open = () => {
    workspace.open(file.path);
    if (isNotebookPath(file.path)) workspace.git.showDiff(file.path);
  };
  const stuck = !staged && !canStage(file);
  const action = staged ? "Unstage" : "Stage";
  return (
    <li className="git-row">
      <button
        className="git-file"
        disabled={!canOpen(file)}
        title={`${file.path}: ${CHANGE_TEXT[file.status]}`}
        onClick={open}
      >
        <span className="files-name">{name}</span>
        {where !== "" && <span className="git-where">{where}</span>}
      </button>
      <i className={`git-mark git-mark--${file.status}`} title={CHANGE_TEXT[file.status]} aria-label={CHANGE_TEXT[file.status]} role="img">
        {CHANGE_LETTER[file.status]}
      </i>
      <button
        className="icon-btn"
        disabled={busy || stuck}
        aria-label={`${action} ${file.path}`}
        title={stuck ? "Resolve the conflict first, then stage the file in the terminal" : action}
        onClick={() => onMove(pathsOf(file, !staged), !staged)}
      >
        {staged ? <Minus /> : <Plus />}
      </button>
    </li>
  );
}

interface ListProps {
  title: string;
  files: FileStatus[];
  folder: string;
  staged: boolean;
  busy: boolean;
  none: string;
  onMove(paths: string[], staged: boolean): void;
}

function List({ title, files, folder, staged, busy, none, onMove }: ListProps) {
  const all = pathsOfAll(files, !staged);
  return (
    <section className="git-list" aria-label={title}>
      <header>
        <h3>{title}</h3>
        <span className="git-count-of">{files.length}</span>
        <span className="grow" />
        <button
          className="icon-btn"
          disabled={busy || all.length === 0}
          aria-label={staged ? "Unstage all" : "Stage all"}
          title={staged ? "Unstage all" : "Stage all"}
          onClick={() => onMove(all, !staged)}
        >
          {staged ? <Minus /> : <Plus />}
        </button>
      </header>
      {files.length === 0 ? (
        <p className="git-none">{none}</p>
      ) : (
        <ul>
          {files.map((file) => (
            <Row key={file.path} file={file} folder={folder} staged={staged} busy={busy} onMove={onMove} />
          ))}
        </ul>
      )}
    </section>
  );
}

/** What the last commit came to: the new commit, git's refusal with its reason, or a failure to run git. */
type Outcome = { made: string; output: string } | { refused: string } | { failed: string };

function Result({ outcome }: { outcome: Outcome }) {
  if ("made" in outcome) {
    return (
      <p className="git-done" role="status">
        Committed <code>{outcome.made}</code>.
      </p>
    );
  }
  return (
    <div className="git-refused" role="alert">
      <p>{"refused" in outcome ? "Git made no commit:" : "The commit could not run:"}</p>
      <pre>{"refused" in outcome ? outcome.refused : outcome.failed}</pre>
    </div>
  );
}

function Repository({ changes }: { changes: Changes }) {
  const { git } = useWorkspace();
  const [message, setMessage] = useState(git.draft);
  const [busy, setBusy] = useState(false);
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const { staged, unstaged } = listsOf(changes.files);
  const takes = staged.length + changes.staged_outside;

  const type = (text: string) => {
    git.draft = text;
    setMessage(text);
  };

  const move = async (paths: string[], to: boolean) => {
    setBusy(true);
    await git.stage(paths, to);
    setBusy(false);
  };

  const commit = async (event: FormEvent) => {
    event.preventDefault();
    if (busy || takes === 0 || message.trim() === "") return;
    setBusy(true);
    setOutcome(null);
    try {
      const done: Committed | { repo: false } = await git.commit(message);
      if (!done.repo) setOutcome({ failed: "This folder is not in a Git repository any more." });
      else if (done.commit === null) setOutcome({ refused: done.output });
      else {
        setOutcome({ made: done.commit, output: done.output });
        type("");
      }
    } catch (error) {
      setOutcome({ failed: error instanceof Error ? error.message : String(error) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <form className="git-commit" onSubmit={(event) => void commit(event)}>
        <textarea
          value={message}
          rows={3}
          placeholder="Commit message"
          aria-label="Commit message"
          onChange={(event) => type(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) void commit(event);
          }}
        />
        <p className={changes.author === null ? "git-as git-as--none" : "git-as"}>
          {changes.author === null ? "Git has no name and email for commits here: set them in the terminal." : `as ${changes.author}`}
        </p>
        <button
          className="btn btn--primary"
          type="submit"
          disabled={busy || takes === 0 || message.trim() === ""}
          title="Commit the staged files. The repository's hooks run, as with git commit in a terminal."
        >
          {busy ? "Working…" : commitLabel(takes)}
        </button>
      </form>
      {outcome !== null && <Result outcome={outcome} />}
      {changes.staged_outside > 0 && (
        <p className="git-outside" role="note">
          {changes.staged_outside} staged {changes.staged_outside === 1 ? "file is" : "files are"} outside the folder Quire
          serves: the commit takes {changes.staged_outside === 1 ? "it" : "them"} too.
        </p>
      )}
      <List
        title="Staged"
        files={staged}
        folder={changes.folder}
        staged
        busy={busy}
        none="Nothing staged. Stage a file with +."
        onMove={(paths, to) => void move(paths, to)}
      />
      <List
        title="Changes"
        files={unstaged}
        folder={changes.folder}
        staged={false}
        busy={busy}
        none="No other change."
        onMove={(paths, to) => void move(paths, to)}
      />
    </>
  );
}

export function GitTab({ active }: { active: boolean }) {
  const { git } = useWorkspace();
  const { tabs } = useWorkspaceView();
  const { changes, changesProblem } = useGitView();
  const file = tabs.active ?? "";

  // Only the page on show reads: every open notebook has a sidebar of its own, and one repository is enough.
  useEffect(() => {
    if (!active) return;
    git.watch(file);
    return () => git.unwatch();
  }, [git, file, active]);

  const head = changes !== null && changes.repo ? headOf(changes) : null;
  return (
    <nav className="git-tab" aria-label="Git">
      <div className="git-bar">
        <GitBranch className="files-icon" aria-hidden="true" />
        {head !== null && changes !== null && changes.repo && (
          <span className="git-branch" title={`Repository ${changes.toplevel}, at ${head.where}`}>
            {head.name} · {head.where}
          </span>
        )}
        <span className="grow" />
        <button className="icon-btn" title="Read the changes again" aria-label="Read the changes again" onClick={() => void git.refresh()}>
          <RefreshCw />
        </button>
      </div>
      {changesProblem !== null && (
        <p className="files-problem" role="alert">
          {changesProblem}
        </p>
      )}
      {changes === null && changesProblem === null && <p className="git-none">Reading the repository…</p>}
      {changes !== null && !changes.repo && (
        <p className="git-none">
          {file === "" ? "This folder is not in a Git repository." : `${file} is not in a Git repository.`} Open a file that is in
          one.
        </p>
      )}
      {changes !== null && changes.repo && <Repository key={changes.toplevel} changes={changes} />}
    </nav>
  );
}
