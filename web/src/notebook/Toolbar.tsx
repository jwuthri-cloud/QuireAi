/** The row of buttons above the notebook: the actions used most, for the selected cell.
 * Every button runs a command, so it does what the key and the palette do, and its tooltip names the key. */

import {
  ArrowDown,
  ArrowUp,
  ClipboardPaste,
  Command as CommandIcon,
  Copy,
  FastForward,
  FolderTree,
  GitBranch,
  ListTree,
  type LucideIcon,
  Play,
  Plus,
  RotateCw,
  Scissors,
  Search,
  Sparkles,
  Split,
  Square,
  SquareTerminal,
  Trash2,
  Variable,
} from "lucide-react";
import { commandById } from "../commands/commands";
import { ExportMenu } from "../export/ExportMenu";
import { GitDiffButton } from "../git/GitParts";
import type { CellKind } from "../protocol/types";
import type { SidebarView } from "../shell/workspace";
import type { NotebookState } from "../sync/reducer";
import { blockOf } from "./arms";
import { type UiState, useUiActions } from "./ui";

interface Tool {
  command: string;
  icon: LucideIcon;
  /** Shown next to the icon. */
  label?: string;
  /** Works without a selected cell. */
  always?: boolean;
}

/** Groups of buttons; a thin line stands between two groups. */
const GROUPS: Tool[][] = [
  [
    { command: "cell.run-advance", icon: Play, label: "Run" },
    { command: "notebook.run-all", icon: FastForward, always: true },
    { command: "kernel.interrupt", icon: Square, always: true },
    { command: "kernel.restart", icon: RotateCw, always: true },
  ],
  [
    { command: "cell.insert-below", icon: Plus, always: true },
    { command: "cell.ask-below", icon: Sparkles, always: true },
    { command: "cell.arms-below", icon: Split, always: true },
  ],
  [
    { command: "cell.cut", icon: Scissors },
    { command: "cell.copy", icon: Copy },
    { command: "cell.paste", icon: ClipboardPaste, always: true },
    { command: "cell.delete", icon: Trash2 },
  ],
  [
    { command: "cell.move-up", icon: ArrowUp },
    { command: "cell.move-down", icon: ArrowDown },
  ],
];

const KINDS: { kind: CellKind; label: string; command: string }[] = [
  { kind: "code", label: "Code", command: "cell.to-code" },
  { kind: "markdown", label: "Text", command: "cell.to-markdown" },
  { kind: "agent", label: "Ask Claude", command: "cell.to-agent" },
  { kind: "raw", label: "Raw", command: "cell.to-raw" },
];

function hint(command: string): string {
  const { title, keys } = commandById(command);
  return keys === undefined ? title : `${title} (${keys})`;
}

/** The views of the sidebar, as the first buttons. */
const SIDEBAR: { view: SidebarView; command: string; icon: LucideIcon }[] = [
  { view: "files", command: "view.files", icon: FolderTree },
  { view: "outline", command: "view.outline", icon: ListTree },
  { view: "git", command: "view.git", icon: GitBranch },
];

export function Toolbar({ state, ui, sidebar }: { state: NotebookState; ui: UiState; sidebar: SidebarView | null }) {
  const actions = useUiActions();
  const selected = state.cells.find((cell) => cell.id === ui.selected);
  const busy = state.runtime.kernel.state === "busy" || state.runtime.kernel.state === "paused";
  const off = (tool: Tool): boolean =>
    (tool.always !== true && selected === undefined) || (tool.command === "kernel.interrupt" && !busy);

  return (
    <div className="toolbar" role="toolbar" aria-label="Notebook actions">
      <div className="tool-group">
        {SIDEBAR.map((entry) => (
          <button
            key={entry.view}
            className="icon-btn"
            aria-label={commandById(entry.command).title}
            aria-pressed={sidebar === entry.view}
            title={hint(entry.command)}
            onClick={() => actions.run(entry.command)}
          >
            <entry.icon />
          </button>
        ))}
      </div>
      {GROUPS.map((group, index) => (
        <div key={index} className="tool-group">
          {group.map((tool) => (
            <button
              key={tool.command}
              className={tool.label === undefined ? "icon-btn" : "icon-btn tool-text"}
              aria-label={commandById(tool.command).title}
              title={hint(tool.command)}
              disabled={off(tool)}
              onClick={() => actions.run(tool.command)}
            >
              <tool.icon />
              {tool.label}
            </button>
          ))}
        </div>
      ))}
      <select
        className="kind-pick"
        aria-label="Kind of the selected cell"
        title="Kind of the selected cell"
        value={selected?.kind ?? "code"}
        disabled={selected === undefined || blockOf(selected) !== null}
        onChange={(event) => {
          const kind = KINDS.find((entry) => entry.kind === event.target.value);
          if (kind !== undefined) actions.run(kind.command);
          event.target.blur(); // back to the notebook: the keys are commands again
        }}
      >
        {KINDS.map(({ kind, label }) => (
          <option key={kind} value={kind}>
            {label}
          </option>
        ))}
      </select>
      <span className="grow" />
      <ExportMenu />
      <GitDiffButton />
      <button className="icon-btn tool-text" title={hint("view.find")} onClick={() => actions.run("view.find")}>
        <Search />
        Find
      </button>
      <button
        className="icon-btn tool-text"
        aria-pressed={ui.drawer === "terminal"}
        title={hint("view.terminal")}
        onClick={() => actions.run("view.terminal")}
      >
        <SquareTerminal />
        Terminal
      </button>
      <button
        className="icon-btn tool-text"
        aria-pressed={ui.drawer === "variables"}
        title={hint("view.variables")}
        onClick={() => actions.run("view.variables")}
      >
        <Variable />
        Variables
      </button>
      <button className="icon-btn tool-text" title={hint("view.palette")} onClick={() => actions.run("view.palette")}>
        <CommandIcon />
        Commands
      </button>
    </div>
  );
}
