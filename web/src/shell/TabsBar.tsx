/** The tabs of the open notebooks and files, in the top bar. A middle click or the cross closes one; a right click opens its menu. */

import { X } from "lucide-react";
import { type CSSProperties, type MouseEvent, useEffect, useMemo, useRef, useState } from "react";
import { useDismiss } from "../lib/useDismiss";
import { dotClass, kernelText } from "../notebook/kernelDot";
import type { NotebookClient } from "../sync/client";
import { useClientView } from "../sync/store";
import { FileTab } from "./FileTab";
import { isNotebookPath } from "./fileKinds";
import { type TabLabel, tabLabels } from "./tabs";
import { useWorkspace, useWorkspaceView } from "./workspace";

interface TabProps {
  path: string;
  label: TabLabel;
  client: NotebookClient;
  active: boolean;
}

function Tab({ path, label, client, active }: TabProps) {
  const workspace = useWorkspace();
  const view = useClientView(client);
  const kernel = view.state?.runtime.kernel.state ?? "off";
  const running = kernel !== "off" && kernel !== "dead";
  // Where the menu opens: at the pointer. Fixed on the page, as the row of tabs cuts off what leaves it.
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);
  const root = useRef<HTMLDivElement>(null);
  useDismiss(menu !== null, () => setMenu(null), root);

  useEffect(() => {
    if (active) root.current?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [active]);

  const close = () => workspace.close(path);
  const onAuxClick = (event: MouseEvent) => {
    if (event.button !== 1) return;
    event.preventDefault();
    close();
  };
  const item = (label: string, action: () => void, disabled = false) => (
    <button
      role="menuitem"
      disabled={disabled}
      onClick={() => {
        setMenu(null);
        action();
      }}
    >
      {label}
    </button>
  );

  return (
    <div
      ref={root}
      className={active ? "tab is-active" : "tab"}
      onMouseDown={(event) => event.button === 1 && event.preventDefault()} // no scrolling by the middle button
      onAuxClick={onAuxClick}
      onContextMenu={(event) => {
        event.preventDefault();
        setMenu({ x: event.clientX, y: event.clientY });
      }}
    >
      <button
        className="tab-main"
        role="tab"
        aria-selected={active}
        title={`${path} · ${kernelText(kernel)}`}
        onClick={() => workspace.open(path)}
      >
        <i className={dotClass(kernel)} aria-hidden="true" />
        <span className="tab-text">
          <span className="tab-name">{label.name}</span>
          {label.folder !== null && <span className="tab-folder">{label.folder}</span>}
        </span>
      </button>
      <button className="tab-close" aria-label={`Close ${path}`} title="Close the tab. The kernel keeps running." onClick={close}>
        <X />
      </button>
      {menu !== null && (
        <div className="menu tab-menu" role="menu" style={{ "--x": `${menu.x}px`, "--y": `${menu.y}px` } as CSSProperties}>
          {item("Shut down the kernel", () => client.kernel("shutdown"), !running)}
          {item("Close the tab", close)}
        </div>
      )}
    </div>
  );
}

export function TabsBar() {
  const workspace = useWorkspace();
  const { tabs } = useWorkspaceView();
  const labels = useMemo(() => tabLabels(tabs.open), [tabs.open]);
  return (
    <div className="tabs" role="tablist" aria-label="Open notebooks and files">
      {tabs.open.map((path) =>
        isNotebookPath(path) ? (
          <Tab key={path} path={path} label={labels.get(path)!} client={workspace.client(path)} active={path === tabs.active} />
        ) : (
          <FileTab key={path} path={path} label={labels.get(path)!} file={workspace.file(path)} active={path === tabs.active} />
        ),
      )}
    </div>
  );
}
