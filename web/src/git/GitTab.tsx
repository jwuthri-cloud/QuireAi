/**
 * The Git view of the sidebar, for the repository that holds the open file: the files the next commit
 * takes and the ones it leaves, a click to move a file between the two, and the commit itself. The
 * served folder may hold several repositories, so the open file says which one.
 */

import "../styles/git.css";
import { GitBranch, Minus, Plus, RefreshCw, Sparkles } from "lucide-react";
import { type FormEvent, useEffect, useState } from "react";
import { canShowChanges } from "./fileChanges";
import { useWorkspace, useWorkspaceView } from "../shell/workspace";
import { useGitView } from "./GitParts";
import { canOpen, canStage, commitLabel, headOf, listsOf, nameOf, pathsOf, pathsOfAll, writeTitle } from "./changes";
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
  // A click shows what changed since the last commit, over the file's tab when there is a file to open.
  const show = () => {
    if (canOpen(file)) workspace.open(file.path);
    workspace.git.showDiff(file.path);
  };
  const stuck = !staged && !canStage(file);
  const action = staged ? "Unstage" : "Stage";
  return (
    <li className="git-row">
      <button
        className="git-file"
        disabled={!canShowChanges(file)}
        title={`${file.path}: ${CHANGE_TEXT[file.status]}. Show the changes.`}
        onClick={show}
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

/**
 * What the last action came to: the new commit, git's refusal with its reason, a failure to run git, or
 * an agent that could not write the message.
 */
type Outcome = { made: string; output: string } | { refused: string } | { failed: string } | { unwritten: string };

const LEAD = {
  refused: "Git made no commit:",
  failed: "The commit could not run:",
  unwritten: "The message could not be written:",
} as const;

function Result({ outcome }: { outcome: Outcome }) {
  if ("made" in outcome) {
    return (
      <p className="git-done" role="status">
        Committed <code>{outcome.made}</code>.
      </p>
    );
  }
  const [lead, text] =
    "refused" in outcome ? [LEAD.refused, outcome.refused]
    : "failed" in outcome ? [LEAD.failed, outcome.failed]
    : [LEAD.unwritten, outcome.unwritten];
  return (
    <div className="git-refused" role="alert">
      <p>{lead}</p>
      <pre>{text}</pre>
    </div>
  );
}

function Repository({ changes }: { changes: Changes }) {
  const { git } = useWorkspace();
  const [message, setMessage] = useState(git.draft);
  const [busy, setBusy] = useState(false);
  /** An agent is writing the message. */
  const [writing, setWriting] = useState(false);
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

  // The answer replaces what is in the box. It also lands in the draft when the tab has left the page meanwhile.
  const write = async () => {
    setWriting(true);
    setOutcome(null);
    try {
      const done = await git.message();
      if (done.repo) type(done.message);
      else setOutcome({ unwritten: "This folder is not in a Git repository any more." });
    } catch (error) {
      setOutcome({ unwritten: error instanceof Error ? error.message : String(error) });
    } finally {
      setWriting(false);
    }
  };

  const commit = async (event: FormEvent) => {
    event.preventDefault();
    if (busy || writing || takes === 0 || message.trim() === "") return;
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
          placeholder={writing ? `${changes.writer ?? "The agent"} is writing…` : "Commit message"}
          aria-label="Commit message"
          readOnly={writing}
          onChange={(event) => type(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) void commit(event);
          }}
        />
        <p className={changes.author === null ? "git-as git-as--none" : "git-as"}>
          {changes.author === null ? "Git has no name and email for commits here: set them in the terminal." : `as ${changes.author}`}
        </p>
        <div className="git-commit-row">
          <button
            className="btn btn--primary"
            type="submit"
            disabled={busy || writing || takes === 0 || message.trim() === ""}
            title="Commit the staged files. The repository's hooks run, as with git commit in a terminal."
          >
            {busy ? "Working…" : commitLabel(takes)}
          </button>
          <button
            className="icon-btn git-write"
            type="button"
            disabled={busy || writing || takes === 0 || changes.writer === null}
            aria-label="Write the commit message"
            aria-busy={writing}
            title={writeTitle(changes.writer, takes)}
            onClick={() => void write()}
          >
            {writing ? <span className="spinner" /> : <Sparkles />}
          </button>
        </div>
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
