/** The drawer under the notebook. It has two tabs: the terminal and the variables of the kernel.
 * Both have one height (`--terminal-h`), set by the drag strip on the drawer's top edge. */

import { Suspense, lazy, useEffect, useState } from "react";
import "../styles/drawer.css";
import { commandById } from "../commands/commands";
import { type DrawerTab, useUiActions } from "../notebook/ui";
import type { NotebookState } from "../sync/reducer";
import { VariablesPane } from "../variables/VariablesPane";

// The terminal brings its own library: it is fetched when the terminal is first shown.
const TerminalPane = lazy(() => import("../terminal/TerminalPane"));

const TABS: readonly { tab: DrawerTab; label: string }[] = [
  { tab: "terminal", label: "Terminal" },
  { tab: "variables", label: "Variables" },
];
/** The command of each tab: it opens the tab, and closes the drawer when the tab is on show. */
const COMMANDS: Record<DrawerTab, string> = { terminal: "view.terminal", variables: "view.variables" };

interface DrawerProps {
  /** The notebook, relative to the served folder. */
  path: string;
  state: NotebookState;
  tab: DrawerTab;
}

export function Drawer({ path, state, tab }: DrawerProps) {
  const actions = useUiActions();
  // The terminal starts a shell on the server: it is made when its tab is first shown. It then stays
  // while the other tab shows, out of sight, so that its screen is not lost.
  const [terminalMade, setTerminalMade] = useState(false);
  useEffect(() => {
    if (tab === "terminal") setTerminalMade(true);
  }, [tab]);

  const hide = () => actions.run(COMMANDS[tab]);
  const tabs = (
    <div className="drawer-tabs" role="tablist" aria-label="Terminal and variables">
      {TABS.map((entry) => (
        <button
          key={entry.tab}
          role="tab"
          aria-selected={entry.tab === tab}
          title={`${entry.label} (${commandById(COMMANDS[entry.tab]).keys})`}
          onClick={() => entry.tab !== tab && actions.run(COMMANDS[entry.tab])}
        >
          {entry.label}
        </button>
      ))}
    </div>
  );

  return (
    <div className="drawer">
      {(terminalMade || tab === "terminal") && (
        <Suspense fallback={null}>
          <TerminalPane path={path} tabs={tabs} hidden={tab !== "terminal"} onHide={hide} />
        </Suspense>
      )}
      {tab === "variables" && <VariablesPane state={state} tabs={tabs} onHide={hide} />}
    </div>
  );
}
