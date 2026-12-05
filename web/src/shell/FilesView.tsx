/**
 * The files of the served folder, as a tree: folders, notebooks and other files. A click on a notebook
 * or a file opens it in a tab; a click on a folder opens it, and makes it the folder where a new
 * notebook goes.
 */

import { BookOpen, ChevronRight, FilePlus, Folder, FolderOpen, NotebookText, RefreshCw } from "lucide-react";
import { type CSSProperties, type FormEvent, useEffect, useId, useMemo, useState, useSyncExternalStore } from "react";
import { GitBar, GitFileMark, GitFolderMark, GitMark, useGitView } from "../git/GitParts";
import { changeOf, folderChanged } from "../git/store";
import { dotClass, kernelText } from "../notebook/kernelDot";
import type { KernelState } from "../protocol/types";
import type { NotebookClient } from "../sync/client";
import { useClientView } from "../sync/store";
import { FILE_ICONS } from "./fileIcons";
import { iconKindOf } from "./fileKinds";
import { type TreeRow, folderOf, newNotebookPath, treeRows } from "./tree";
import { useWorkspace, useWorkspaceView } from "./workspace";

function KernelMark({ state }: { state: KernelState }) {
  if (state === "off" || state === "dead") return null;
  return <i className={dotClass(state)} title={kernelText(state)} aria-label={kernelText(state)} role="img" />;
}

/** The kernel of an open notebook, as its page knows it now. */
function LiveKernelMark({ client }: { client: NotebookClient }) {
  return <KernelMark state={useClientView(client).state?.runtime.kernel.state ?? "off"} />;
}

function NewNotebook({ folder, onDone }: { folder: string; onDone(): void }) {
  const workspace = useWorkspace();
  const [name, setName] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const id = useId();

  const create = async (event: FormEvent) => {
    event.preventDefault();
    if (name.trim() === "" || busy) return;
    setBusy(true);
    const why = await workspace.create(newNotebookPath(folder, name));
    setBusy(false);
    if (why === null) onDone();
    else setProblem(why);
  };

  return (
    <form className="files-new" onSubmit={(event) => void create(event)}>
      <label className="files-new-where" htmlFor={id}>
        New notebook in {folder === "" ? "the top folder" : <code>{folder}/</code>}
      </label>
      <input
        id={id}
        autoFocus
        value={name}
        placeholder="name, for example lr-sweep"
        onChange={(event) => {
          setName(event.target.value);
          setProblem(null);
        }}
        onKeyDown={(event) => {
          if (event.key === "Escape") onDone();
        }}
      />
      {problem !== null && (
        <p className="files-problem" role="alert">
          {problem}
        </p>
      )}
    </form>
  );
}

export function FilesView({ active }: { active: boolean }) {
  const workspace = useWorkspace();
  const { files } = workspace;
  const view = useSyncExternalStore(files.subscribe, files.getView);
  const { tabs } = useWorkspaceView();
  const rows = useMemo(() => treeRows(view.folders, view.expanded), [view.folders, view.expanded]);
  const [naming, setNaming] = useState(false);
  const { status } = useGitView();
  const repo = status !== null && status.repo ? status : null;
  const { git } = workspace;
  const reload = () => {
    void files.refresh();
    void git.refresh();
  };

  // Shown again: files may have come or gone, and kernels started or stopped, since the last look.
  useEffect(() => {
    if (!active) return;
    void files.refresh();
    void git.refresh();
  }, [active, files, git]);

  const click = (row: TreeRow) => {
    const { entry } = row;
    if (entry.kind === "folder") {
      files.select(entry.path);
      files.toggle(entry.path);
    } else {
      files.select(folderOf(entry.path));
      workspace.open(entry.path);
    }
  };

  return (
    <nav className="files" aria-label="Files">
      <div className="files-actions">
        <button className="icon-btn" title="New notebook in the selected folder" aria-label="New notebook" onClick={() => setNaming(true)}>
          <FilePlus />
        </button>
        <button className="icon-btn" title="List the files again" aria-label="List the files again" onClick={reload}>
          <RefreshCw />
        </button>
      </div>
      <GitBar />
      {naming && <NewNotebook folder={view.selected} onDone={() => setNaming(false)} />}
      {[...view.problems.values()].map((problem) => (
        <p key={problem} className="files-problem" role="alert">
          {problem}
        </p>
      ))}
      {rows.length === 0 && view.folders.has("") ? (
        <p className="files-none">No file or folder here yet.</p>
      ) : (
        <ul>
          {rows.map((row) => {
            const { entry } = row;
            const open = entry.kind !== "folder" && tabs.open.includes(entry.path);
            const Icon =
              entry.kind === "folder" ? (row.open ? FolderOpen : Folder)
              : entry.kind === "file" ? FILE_ICONS[iconKindOf(entry.path)]
              : open ? BookOpen : NotebookText;
            const classes = ["files-entry", open && "is-open", entry.kind === "folder" && entry.path === view.selected && "is-selected"];
            const change = repo !== null && entry.kind !== "folder" ? changeOf(repo, entry.path) : null;
            const folderMark = repo !== null && entry.kind === "folder" && folderChanged(repo, entry.path);
            return (
              <li key={entry.path} className={change === null ? undefined : "has-git-mark"}>
                <button
                  className={classes.filter(Boolean).join(" ")}
                  style={{ "--depth": row.depth } as CSSProperties}
                  aria-expanded={entry.kind === "folder" ? row.open : undefined}
                  aria-current={entry.path === tabs.active ? "page" : undefined}
                  title={open ? `${entry.path} · open in a tab` : entry.path}
                  onClick={() => click(row)}
                >
                  <span className="files-chevron">{entry.kind === "folder" && <ChevronRight />}</span>
                  <Icon className="files-icon" />
                  <span className="files-name">{entry.name}</span>
                  {open && entry.kind === "notebook" ? (
                    <LiveKernelMark client={workspace.client(entry.path)} />
                  ) : (
                    entry.kernel !== null && <KernelMark state={entry.kernel} />
                  )}
                  {folderMark && <GitFolderMark />}
                </button>
                {change !== null &&
                  (entry.kind === "notebook" ? <GitMark path={entry.path} change={change} /> : <GitFileMark path={entry.path} change={change} />)}
                {row.loading && <p className="files-loading" style={{ "--depth": row.depth + 1 } as CSSProperties}>Loading…</p>}
              </li>
            );
          })}
        </ul>
      )}
    </nav>
  );
}
