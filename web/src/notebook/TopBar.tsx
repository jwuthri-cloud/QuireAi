/** Top bar: where you are, saved state, the kernel, theme. */

import { Moon, PanelRight, RotateCw, Square, Sun } from "lucide-react";
import { toggleTheme, useTheme } from "../lib/theme";
import type { KernelInfo } from "../protocol/types";
import type { Connection } from "../sync/client";
import type { NotebookState } from "../sync/reducer";
import { useClient } from "../sync/store";
import { type UiState, useUiActions } from "./ui";

function savedText(state: NotebookState, connection: Connection): string {
  if (connection !== "open") return "reconnecting…";
  if (state.runtime.external_change) return "changed on disk";
  return state.runtime.dirty ? "edited" : "saved";
}

function dotClass(kernel: KernelInfo): string {
  if (kernel.state === "idle") return "dot dot--live";
  if (kernel.state === "busy" || kernel.state === "starting") return "dot dot--busy";
  return "dot";
}

function KernelControls({ kernel }: { kernel: KernelInfo }) {
  const client = useClient();
  const stopped = kernel.state === "off" || kernel.state === "dead";
  return (
    <>
      <button
        className="pill"
        title={kernel.python ?? "The kernel starts when you run a cell"}
        aria-label={stopped ? "Start the kernel" : `Kernel ${kernel.state}`}
        onClick={stopped ? () => client.kernel("start") : undefined}
      >
        <i className={dotClass(kernel)} />
        {stopped ? `kernel ${kernel.state}` : kernel.state}
        {kernel.label !== null && ` · ${kernel.label}`}
      </button>
      {!stopped && (
        <>
          <button className="icon-btn" aria-label="Interrupt the kernel" onClick={() => client.kernel("interrupt")}>
            <Square />
          </button>
          <button className="icon-btn" aria-label="Restart the kernel" onClick={() => client.kernel("restart")}>
            <RotateCw />
          </button>
        </>
      )}
    </>
  );
}

interface TopBarProps {
  state: NotebookState;
  connection: Connection;
  ui: UiState;
}

export function TopBar({ state, connection, ui }: TopBarProps) {
  const actions = useUiActions();
  const theme = useTheme();
  const cut = state.path.lastIndexOf("/");
  const folder = cut === -1 ? "" : state.path.slice(0, cut);
  return (
    <header className="topbar">
      <a className="wordmark" href="/" aria-label="Quire: all notebooks">
        Quire
      </a>
      <div className="crumbs">
        {folder !== "" && <span>{folder} /</span>}
        <span className="file">{state.path.slice(cut + 1)}</span>
        <span className="saved" role="status">
          {savedText(state, connection)}
        </span>
      </div>
      <span className="spacer" />
      <KernelControls kernel={state.runtime.kernel} />
      <button className="icon-btn" aria-label="Switch theme" onClick={toggleTheme}>
        {theme === "dark" ? <Sun /> : <Moon />}
      </button>
      <button
        className="icon-btn"
        aria-label={ui.panel ? "Hide the Claude panel" : "Show the Claude panel"}
        aria-pressed={ui.panel}
        onClick={() => actions.run("view.panel")}
      >
        <PanelRight />
      </button>
    </header>
  );
}
