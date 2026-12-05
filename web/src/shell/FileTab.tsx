/** The tab of a file that is not a notebook: no kernel dot, and a mark while it has unsaved edits. */

import "../styles/file.css";
import { X } from "lucide-react";
import { type MouseEvent, useEffect, useRef, useSyncExternalStore } from "react";
import { type FileDocument, isUnsaved } from "./fileDocument";
import { FILE_ICONS } from "./fileIcons";
import { iconKindOf } from "./fileKinds";
import type { TabLabel } from "./tabs";
import { useWorkspace } from "./workspace";

interface FileTabProps {
  path: string;
  label: TabLabel;
  file: FileDocument;
  active: boolean;
}

export function FileTab({ path, label, file, active }: FileTabProps) {
  const workspace = useWorkspace();
  const unsaved = isUnsaved(useSyncExternalStore(file.subscribe, file.getView));
  const root = useRef<HTMLDivElement>(null);
  const Icon = FILE_ICONS[iconKindOf(path)];

  useEffect(() => {
    if (active) root.current?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [active]);

  const close = () => workspace.close(path);
  const onAuxClick = (event: MouseEvent) => {
    if (event.button !== 1) return;
    event.preventDefault();
    close();
  };

  return (
    <div
      ref={root}
      className={active ? "tab is-active" : "tab"}
      onMouseDown={(event) => event.button === 1 && event.preventDefault()} // no scrolling by the middle button
      onAuxClick={onAuxClick}
    >
      <button
        className="tab-main"
        role="tab"
        aria-selected={active}
        title={unsaved ? `${path} · unsaved edits` : path}
        onClick={() => workspace.open(path)}
      >
        <Icon className="tab-icon" aria-hidden="true" />
        <span className="tab-text">
          <span className="tab-name">{label.name}</span>
          {label.folder !== null && <span className="tab-folder">{label.folder}</span>}
        </span>
        {unsaved && <i className="tab-unsaved" role="img" aria-label="Unsaved edits" />}
      </button>
      <button className="tab-close" aria-label={`Close ${path}`} title="Close the tab" onClick={close}>
        <X />
      </button>
    </div>
  );
}
