/**
 * One open file that is not a notebook, in the same window frame as a notebook: the top bar with the
 * tabs, the sidebar, the theme menu. No cell toolbar, drawer or Claude panel. A bar under the tabs shows
 * the path, the state and Save. While the page is on show it owns the keyboard: `Cmd+S` saves and
 * `Cmd+Shift+E` shows or hides the files; the notebooks' keys do not act here.
 */

import "../styles/file.css";
import { GitCompare, Save } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useSyncExternalStore } from "react";
import { changedFile } from "../git/fileChanges";
import { useGitView } from "../git/GitParts";
import { ThemeMenu } from "../lib/ThemeMenu";
import { type FileDocument, type FileStatus, type FileView, fileStatus, isUnsaved } from "./fileDocument";
import { formatBytes, lineSeparatorOf, viewerOf } from "./fileKinds";
import { ImageView, NoView, TextView } from "./FileViewers";
import { Sidebar, SidebarResizer } from "./Sidebar";
import { WindowBar } from "./WindowBar";
import { useWorkspace, useWorkspaceView } from "./workspace";

const IS_MAC = navigator.userAgent.includes("Mac");
const SAVE_KEY = IS_MAC ? "⌘S" : "Ctrl+S";

const STATUS_TEXT: Record<FileStatus, string> = {
  loading: "opening…",
  failed: "not open",
  saved: "saved",
  unsaved: "unsaved edits",
  saving: "saving…",
  "changed on disk": "changed on disk",
};

function FileBar({ file, view }: { file: FileDocument; view: FileView }) {
  const workspace = useWorkspace();
  const status = fileStatus(view);
  const text = view.info?.kind === "text";
  const changed = changedFile(useGitView(), file.path) !== null;
  return (
    <div className="toolbar file-bar" role="toolbar" aria-label="File">
      <code className="file-path" title={file.path}>
        {file.path}
      </code>
      {view.info !== null && <span className="file-size">{formatBytes(view.info.size)}</span>}
      <span className="grow" />
      {view.problem !== null && view.info !== null && (
        <span className="file-problem" role="alert">
          {view.problem}
        </span>
      )}
      {changed && (
        <button
          className="icon-btn tool-text"
          title="Show the changes against the last Git commit"
          onClick={() => workspace.git.showDiff(file.path)}
        >
          <GitCompare />
          Changes
        </button>
      )}
      {view.conflict ? (
        <>
          <span className="file-conflict" role="alert">
            The file changed on disk since it was read.
          </span>
          <button className="icon-btn tool-text" onClick={() => void file.load()}>
            Reload from disk
          </button>
          <button className="icon-btn tool-text" onClick={() => void file.save(true)}>
            Overwrite
          </button>
        </>
      ) : (
        text && (
          <>
            <span className="file-status" role="status">
              {STATUS_TEXT[status]}
            </span>
            <button
              className="icon-btn tool-text"
              title={`Save (${SAVE_KEY})`}
              disabled={status !== "unsaved"}
              onClick={() => void file.save()}
            >
              <Save />
              Save
            </button>
          </>
        )
      )}
    </div>
  );
}

function FileBody({ file, view }: { file: FileDocument; view: FileView }) {
  const crlf = useMemo(() => view.saved !== null && lineSeparatorOf(view.saved) !== null, [view.saved]);
  if (view.info === null) {
    return view.problem === null ? (
      <p className="file-message" role="status">
        Opening the file…
      </p>
    ) : (
      <div className="file-message" role="alert">
        <p>{view.problem}</p>
        <button className="btn" onClick={() => void file.load()}>
          Try again
        </button>
      </div>
    );
  }
  switch (viewerOf(view.info)) {
    case "text":
      return <TextView key={crlf ? "crlf" : "lf"} file={file} view={view} crlf={crlf} />;
    case "image":
      return <ImageView key={view.info.version} info={view.info} />;
    case "none":
      return <NoView info={view.info} />;
  }
}

interface FilePageProps {
  /** The file, relative to the served folder. */
  path: string;
  file: FileDocument;
  /** The page on show. */
  active: boolean;
}

export function FilePage({ path, file, active }: FilePageProps) {
  const workspace = useWorkspace();
  const { sidebar } = useWorkspaceView();
  const view = useSyncExternalStore(file.subscribe, file.getView);
  const page = useRef<HTMLDivElement>(null);
  /** Read from the page itself, not from the props: it is right also in a handler that runs while the page changes. */
  const shown = useCallback(() => page.current !== null && !page.current.inert, []);

  useEffect(() => file.start(), [file]);

  // On show, and back in the window: the file may have changed on disk.
  useEffect(() => {
    if (!active) return;
    void file.check();
    const onFocus = () => void file.check();
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, [active, file]);

  useLayoutEffect(() => {
    if (active) {
      document.title = `${path.slice(path.lastIndexOf("/") + 1)} · Quire`;
      return;
    }
    const focused = document.activeElement;
    if (focused instanceof HTMLElement && page.current?.contains(focused)) focused.blur();
  }, [active, path]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (!shown() || !(IS_MAC ? event.metaKey : event.ctrlKey) || event.altKey) return;
      const key = event.key.toLowerCase();
      if (key === "s" && !event.shiftKey) {
        event.preventDefault();
        void file.save();
      } else if (key === "e" && event.shiftKey) {
        event.preventDefault();
        workspace.setSidebar(workspace.getView().sidebar === null ? "files" : null);
      } else if (key === "g" && event.shiftKey) {
        event.preventDefault();
        workspace.setSidebar(workspace.getView().sidebar === "git" ? null : "git");
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [file, shown, workspace]);

  // Unsaved edits: the browser asks before a reload or a close of the window drops them.
  const unsaved = isUnsaved(view);
  useEffect(() => {
    if (!unsaved) return;
    const onLeave = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", onLeave);
    return () => window.removeEventListener("beforeunload", onLeave);
  }, [unsaved]);

  return (
    <div ref={page} className="page" inert={!active}>
      <div className="app no-panel">
        <WindowBar>
          <span className="spacer" />
          <ThemeMenu />
        </WindowBar>
        <FileBar file={file} view={view} />
        {sidebar !== null && (
          <>
            <Sidebar view={sidebar} outline={null} active={active} />
            <SidebarResizer frame={page} />
          </>
        )}
        <main className="sheet file-sheet">
          <FileBody file={file} view={view} />
        </main>
      </div>
    </div>
  );
}
