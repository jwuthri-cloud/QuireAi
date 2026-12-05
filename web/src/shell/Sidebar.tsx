/** The sidebar on the left of the notebook. It shows the files of the served folder, or the outline of the notebook. */

import "../styles/shell.css";
import type { ReactNode, RefObject } from "react";
import { commandById } from "../commands/commands";
import { Resizer } from "../lib/Resizer";
import { FilesView } from "./FilesView";
import { type SidebarView, useWorkspace } from "./workspace";

const VIEWS: readonly { view: SidebarView; label: string; command: string }[] = [
  { view: "files", label: "Files", command: "view.files" },
  { view: "outline", label: "Outline", command: "view.outline" },
];

interface SidebarProps {
  view: SidebarView;
  /** The outline of the notebook on this page; null where no notebook is open. */
  outline: ReactNode | null;
  /** The page is the one on show. */
  active: boolean;
}

/** The strip on the right edge of the sidebar. `frame` holds the sidebar: a page, or the empty window. */
export function SidebarResizer({ frame }: { frame: RefObject<HTMLElement | null> }) {
  const workspace = useWorkspace();
  return (
    <Resizer
      axis="x"
      place="resizer--sidebar"
      partBefore
      label="Resize the sidebar"
      measure={() => frame.current?.querySelector(".sidebar")?.getBoundingClientRect().width ?? 0}
      sizeAt={(pointer) => pointer.clientX - (frame.current?.getBoundingClientRect().left ?? 0)}
      onResize={(size) => workspace.setSidebarWidth(size)}
    />
  );
}

export function Sidebar({ view, outline, active }: SidebarProps) {
  const workspace = useWorkspace();
  return (
    <aside className="sidebar" aria-label="Sidebar">
      <div className="sidebar-head">
        <div className="seg" role="tablist" aria-label="Files and outline">
          {VIEWS.map((entry) => (
            <button
              key={entry.view}
              role="tab"
              aria-selected={entry.view === view}
              title={`${entry.label} (${commandById(entry.command).keys})`}
              disabled={entry.view === "outline" && outline === null}
              onClick={() => workspace.setSidebar(entry.view)}
            >
              {entry.label}
            </button>
          ))}
        </div>
      </div>
      {view === "files" || outline === null ? <FilesView active={active} /> : outline}
    </aside>
  );
}
