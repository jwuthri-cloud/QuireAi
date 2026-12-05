/**
 * The window: one page for each open notebook or file, in one place. Only the active page is on show; the
 * others stay mounted out of sight (inert, not rendered), so each keeps its editors, scroll position,
 * panel and live link, and comes back at once.
 */

import "../styles/shell.css";
import { X } from "lucide-react";
import { useEffect, useRef } from "react";
import { FileDiff } from "../git/FileDiff";
import { useGitView } from "../git/GitParts";
import { ThemeMenu } from "../lib/ThemeMenu";
import { NotebookPage } from "../notebook/NotebookPage";
import { isUnsaved } from "./fileDocument";
import { FilePage } from "./FilePage";
import { isNotebookPath } from "./fileKinds";
import { Sidebar, SidebarResizer } from "./Sidebar";
import { WindowBar } from "./WindowBar";
import { type Workspace, WorkspaceContext, useWorkspace, useWorkspaceView } from "./workspace";

/** No notebook is open: the files, to open one or make one. */
function EmptyWindow() {
  const frame = useRef<HTMLDivElement>(null);
  const { sidebar } = useWorkspaceView();
  return (
    <div ref={frame} className="app no-panel app--empty">
      <WindowBar>
        <span className="spacer" />
        <ThemeMenu />
      </WindowBar>
      <Sidebar view={sidebar === "git" ? "git" : "files"} outline={null} active />
      <SidebarResizer frame={frame} />
      <main className="sheet">
        <div className="empty-window">
          <span className="wordmark">Quire</span>
          <p>Open a notebook from the files on the left, or make a new one there.</p>
        </div>
      </main>
    </div>
  );
}

function WindowNotice({ text }: { text: string }) {
  const workspace = useWorkspace();
  return (
    <div className="notices" role="status">
      <div className="notice notice--error">
        <span>{text}</span>
        <button className="icon-btn" aria-label="Dismiss" onClick={() => workspace.dismissNotice()}>
          <X />
        </button>
      </div>
    </div>
  );
}

function Pages() {
  const workspace = useWorkspace();
  const { tabs, notice } = useWorkspaceView();
  const { diff } = useGitView();
  // A notebook shows its own changes, cell by cell, on its page. A file that is gone has no page.
  const fileDiff = diff !== null && !isNotebookPath(diff) ? diff : null;
  return (
    <>
      <div className="shell">
        {tabs.open.length === 0 ? (
          <EmptyWindow />
        ) : (
          tabs.open.map((path) =>
            isNotebookPath(path) ? (
              <NotebookPage key={path} path={path} client={workspace.client(path)} active={path === tabs.active} />
            ) : (
              <FilePage key={path} path={path} file={workspace.file(path)} active={path === tabs.active} />
            ),
          )
        )}
      </div>
      {fileDiff !== null && (
        <FileDiff
          key={fileDiff}
          path={fileDiff}
          unsaved={tabs.open.includes(fileDiff) && isUnsaved(workspace.file(fileDiff).getView())}
          onClose={() => workspace.git.closeDiff()}
        />
      )}
      {notice !== null && <WindowNotice text={notice} />}
    </>
  );
}

export function Shell({ workspace }: { workspace: Workspace }) {
  useEffect(() => {
    const onPop = () => workspace.follow(location.search);
    // Back in the window: files may have changed outside Quire.
    const onFocus = () => {
      void workspace.files.refresh();
      void workspace.git.refresh();
    };
    window.addEventListener("popstate", onPop);
    window.addEventListener("focus", onFocus);
    return () => {
      window.removeEventListener("popstate", onPop);
      window.removeEventListener("focus", onFocus);
    };
  }, [workspace]);

  return (
    <WorkspaceContext value={workspace}>
      <Pages />
    </WorkspaceContext>
  );
}
