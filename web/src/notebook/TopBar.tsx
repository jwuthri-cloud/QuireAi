/** Top bar: the tabs of the open notebooks, then this one's saved state and kernel, the theme, the panel. */

import { PanelRight } from "lucide-react";
import { ThemeMenu } from "../lib/ThemeMenu";
import type { KernelInfo } from "../protocol/types";
import { WindowBar } from "../shell/WindowBar";
import type { Connection } from "../sync/client";
import type { NotebookState } from "../sync/reducer";
import { useClient } from "../sync/store";
import { dotClass } from "./kernelDot";
import { type UiState, useUiActions } from "./ui";

function savedText(state: NotebookState, connection: Connection): string {
  if (connection !== "open") return "reconnecting…";
  if (state.runtime.external_change) return "changed on disk";
  return state.runtime.dirty ? "edited" : "saved";
}

/** What the kernel pill says on hover: the interpreter, and the rich that draws the output. */
export function kernelTitle(kernel: KernelInfo): string {
  if (kernel.python === null) return "The kernel starts when you run a cell";
  return kernel.rich === null ? kernel.python : `${kernel.python}\nOutput: ${kernel.rich}`;
}

/** The kernel's state. Stop and restart are in the toolbar below. */
function KernelPill({ kernel }: { kernel: KernelInfo }) {
  const client = useClient();
  const stopped = kernel.state === "off" || kernel.state === "dead";
  return (
    <button
      className="pill"
      title={kernelTitle(kernel)}
      aria-label={stopped ? "Start the kernel" : `Kernel ${kernel.state}`}
      onClick={stopped ? () => client.kernel("start") : undefined}
    >
      <i className={dotClass(kernel.state)} />
      {stopped ? `kernel ${kernel.state}` : kernel.state}
      {kernel.label !== null && ` · ${kernel.label}`}
    </button>
  );
}

interface TopBarProps {
  state: NotebookState;
  connection: Connection;
  ui: UiState;
}

export function TopBar({ state, connection, ui }: TopBarProps) {
  const actions = useUiActions();
  return (
    <WindowBar>
      <span className="saved" role="status">
        {savedText(state, connection)}
      </span>
      <KernelPill kernel={state.runtime.kernel} />
      <ThemeMenu />
      <button
        className="icon-btn"
        aria-label={ui.panel ? "Hide the Claude panel" : "Show the Claude panel"}
        aria-pressed={ui.panel}
        onClick={() => actions.run("view.panel")}
      >
        <PanelRight />
      </button>
    </WindowBar>
  );
}
