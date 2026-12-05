/** Every action of the notebook, by id. The keyboard, the palette and the buttons all go through here. */

import { DEBUG_COMMANDS } from "../debugger/commands";
import { runExport } from "../export/run";
import { THEMES, nextTheme, setTheme } from "../lib/theme";
import { type Place, armOf, blockAt, blockOf, home, mainCells, sameArm } from "../notebook/arms";
import type { DrawerTab, UiActions, UiState } from "../notebook/ui";
import { cellsOnPage, folds } from "../outline/sections";
import type { Cell, CellKind } from "../protocol/types";
import type { SidebarView } from "../shell/workspace";
import type { NotebookClient } from "../sync/client";
import { flagsOf } from "../sync/ops";
import type { NotebookState } from "../sync/reducer";

export interface CommandContext {
  client: NotebookClient;
  state: NotebookState;
  ui: UiState;
  /** The view of the window's sidebar, or null when it is hidden. */
  sidebar: SidebarView | null;
  actions: UiActions;
  setPanel(open: boolean): void;
  /** Opens the drawer under the notebook on one of its tabs; null closes it. */
  setDrawer(tab: DrawerTab | null): void;
  setSidebar(view: SidebarView | null): void;
  focusComposer(): void;
  /** Shows the find bar and puts the cursor in it. */
  openFind(): void;
  /** Shows the notebook's changes against its last Git commit. */
  showDiff(): void;
}

export interface Command {
  id: string;
  title: string;
  /** Shortcut as shown to the user. */
  keys?: string;
  run(ctx: CommandContext): void;
}

function selected(ctx: CommandContext): { cell: Cell; index: number } | null {
  const index = ctx.state.cells.findIndex((cell) => cell.id === ctx.ui.selected);
  const cell = ctx.state.cells[index];
  return cell === undefined ? null : { cell, index };
}

/** Runs a cell the way its kind runs: code on the kernel, an agent cell as a turn, text by rendering it. */
function runCell(ctx: CommandContext, cell: Cell): void {
  if (cell.kind === "code") void ctx.client.run([cell.id]);
  else if (cell.kind === "agent") {
    if (flagsOf(cell).collapsed === true) ctx.client.setFlag(cell.id, "collapsed", null); // show the new answer
    void ctx.client.askFromCell(cell.id);
  }
  ctx.actions.leaveEdit();
}

/**
 * Where a cell goes that is added above or below the selected one. In an arm, the new cell is one of
 * that arm's cells. A block of arms is one thing: a cell goes above or below all of it, and so does a
 * question for Claude that is added from inside an arm.
 */
function place(ctx: CommandContext, offset: 0 | 1, kind: CellKind): Place {
  const { cells } = ctx.state;
  const at = selected(ctx);
  if (at === null) return { index: cells.length, arm: null };
  const arm = armOf(at.cell);
  const block = blockAt(cells, at.cell);
  if (arm !== null && kind !== "agent") return { index: at.index + offset, arm };
  if (block !== null) return { index: arm === null && offset === 0 ? block.index : block.end, arm: null };
  return { index: at.index + offset, arm: null };
}

function insert(ctx: CommandContext, offset: 0 | 1, kind: CellKind, thenEdit: boolean): void {
  const { index, arm } = place(ctx, offset, kind);
  const id = ctx.client.insertCell(index, kind, "", arm);
  if (thenEdit) ctx.actions.edit(id);
  else ctx.actions.select(id);
}

/** Moves the selected cell one place. A cell of an arm stays in its arm; any other cell jumps a whole block. */
function move(ctx: CommandContext, step: -1 | 1): void {
  const { cells } = ctx.state;
  const at = selected(ctx);
  const next = cells[(at?.index ?? -1) + step];
  if (at === null || next === undefined || blockOf(at.cell) !== null) return;
  const arm = armOf(at.cell);
  if (arm !== null) {
    if (sameArm(arm, armOf(next))) ctx.client.moveCell(at.cell.id, at.index + step);
    return;
  }
  const block = blockAt(cells, next);
  if (block === null) ctx.client.moveCell(at.cell.id, at.index + step);
  else ctx.client.moveCell(at.cell.id, step === 1 ? block.end - 1 : block.index);
}

/** Selects the cell above or below on the page: the cells of a closed tab and of a folded section are not on it. */
function step(ctx: CommandContext, by: -1 | 1): void {
  const shown = cellsOnPage(ctx.state.cells, ctx.ui.tabs);
  const index = shown.findIndex((cell) => cell.id === ctx.ui.selected);
  const next = shown[index === -1 ? 0 : index + by];
  if (next !== undefined) ctx.actions.select(next.id);
}

function toggleFlag(ctx: CommandContext, key: "pinned" | "hidden" | "collapsed"): void {
  const at = selected(ctx);
  if (at === null || blockOf(at.cell) !== null) return;
  ctx.client.setFlag(at.cell.id, key, flagsOf(at.cell)[key] === true ? null : true);
}

/** Folds (true), unfolds (false) or toggles (null) the section under the selected cell, when that cell starts one. */
function fold(ctx: CommandContext, to: boolean | null): void {
  const at = selected(ctx);
  if (at === null || !folds(ctx.state.cells).sections.has(at.cell.id)) return;
  const folded = flagsOf(at.cell).folded === true;
  if ((to ?? !folded) !== folded) ctx.client.setFlag(at.cell.id, "folded", folded ? null : true);
}

/** The code cells of the notebook itself. The cells of arms are not part of its run: each arm has its own variables. */
function codeCells(ctx: CommandContext): string[] {
  return mainCells(ctx.state.cells)
    .filter((cell) => cell.kind === "code")
    .map((cell) => cell.id);
}

/** Selects a cell this page just put into the notebook, if there is one. */
function selectNew(ctx: CommandContext, id: string | null): void {
  if (id !== null) ctx.actions.select(id);
}

/** For commands that act on one cell. A block of arms is not a cell: it has its own buttons. */
function withSelected(action: (ctx: CommandContext, cell: Cell) => void): (ctx: CommandContext) => void {
  return (ctx) => {
    const at = selected(ctx);
    if (at !== null && blockOf(at.cell) === null) action(ctx, at.cell);
  };
}

/** Opens the drawer on a tab. When that tab is the one on show, closes the drawer. */
function toggleDrawer(ctx: CommandContext, tab: DrawerTab): void {
  ctx.setDrawer(ctx.ui.drawer === tab ? null : tab);
}

/** Shows the sidebar with a view. When that view is the one on show, hides the sidebar. */
function toggleSidebar(ctx: CommandContext, view: SidebarView): void {
  ctx.setSidebar(ctx.sidebar === view ? null : view);
}

export const COMMANDS: readonly Command[] = [
  { id: "cell.run", title: "Run cell", keys: "⌘↵", run: withSelected(runCell) },
  {
    id: "cell.run-advance",
    title: "Run cell and go to the next",
    keys: "⇧↵",
    run(ctx) {
      const at = selected(ctx);
      if (at === null) return;
      runCell(ctx, at.cell);
      const shown = cellsOnPage(ctx.state.cells, ctx.ui.tabs);
      const place = shown.findIndex((cell) => cell.id === at.cell.id);
      // A cell that its own text put under a fold while it was typed: stay on it, its section opens.
      if (place === -1) return;
      const next = shown[place + 1];
      const arm = armOf(at.cell);
      // The last cell of an arm, or of the notebook: go on in a new cell of the same kind of place.
      if (next !== undefined && (arm === null || sameArm(arm, armOf(next)))) ctx.actions.select(next.id);
      else if (arm !== null) ctx.actions.edit(ctx.client.insertCell(at.index + 1, "code", "", arm));
      else if (next === undefined) insert(ctx, 1, "code", true);
    },
  },
  { id: "notebook.run-all", title: "Run all code cells", run: (ctx) => void ctx.client.run(codeCells(ctx)) },
  {
    id: "notebook.restart-run-all",
    title: "Restart kernel and run all code cells",
    run(ctx) {
      ctx.client.kernel("restart");
      void ctx.client.run(codeCells(ctx));
    },
  },
  { id: "cell.edit", title: "Edit cell", keys: "↵", run: withSelected((ctx, cell) => ctx.actions.edit(cell.id)) },
  { id: "select.prev", title: "Select the cell above", keys: "k", run: (ctx) => step(ctx, -1) },
  { id: "select.next", title: "Select the cell below", keys: "j", run: (ctx) => step(ctx, 1) },
  { id: "cell.insert-above", title: "Insert code cell above", keys: "a", run: (ctx) => insert(ctx, 0, "code", false) },
  { id: "cell.insert-below", title: "Insert code cell below", keys: "b", run: (ctx) => insert(ctx, 1, "code", false) },
  { id: "cell.insert-text", title: "Insert text cell below", run: (ctx) => insert(ctx, 1, "markdown", true) },
  {
    id: "cell.arms-below",
    title: "New arms block below: try several approaches side by side",
    run: (ctx) => void ctx.client.newArms(selected(ctx)?.cell.id ?? null),
  },
  { id: "cell.ask-below", title: "Ask Claude in a new cell below", keys: "c", run: (ctx) => insert(ctx, 1, "agent", true) },
  { id: "cell.delete", title: "Delete cell", keys: "d d", run: withSelected((ctx, cell) => ctx.client.deleteCell(cell.id)) },
  { id: "cell.cut", title: "Cut cell", keys: "x", run: withSelected((ctx, cell) => ctx.client.cutCell(cell.id)) },
  { id: "cell.copy", title: "Copy cell", keys: "⌘C", run: withSelected((ctx, cell) => ctx.client.copyCell(cell.id)) },
  {
    id: "cell.paste",
    title: "Paste cell below",
    keys: "v",
    run(ctx) {
      const { index, arm } = place(ctx, 1, ctx.client.clipboardKind ?? "code");
      selectNew(ctx, ctx.client.pasteCell(index, arm));
    },
  },
  {
    id: "cell.undo-delete",
    title: "Put back the deleted cell",
    keys: "z",
    run: (ctx) => selectNew(ctx, ctx.client.undoDelete((cell, index) => home(ctx.state.cells, cell, index))),
  },
  { id: "cell.move-up", title: "Move cell up", run: (ctx) => move(ctx, -1) },
  { id: "cell.move-down", title: "Move cell down", run: (ctx) => move(ctx, 1) },
  { id: "cell.to-code", title: "Change cell to code", keys: "y", run: withSelected((ctx, cell) => void ctx.client.setKind(cell.id, "code")) },
  { id: "cell.to-markdown", title: "Change cell to text", keys: "m", run: withSelected((ctx, cell) => void ctx.client.setKind(cell.id, "markdown")) },
  { id: "cell.to-raw", title: "Change cell to raw", keys: "r", run: withSelected((ctx, cell) => void ctx.client.setKind(cell.id, "raw")) },
  { id: "cell.to-agent", title: "Change cell to a question for Claude", run: withSelected((ctx, cell) => void ctx.client.setKind(cell.id, "agent")) },
  { id: "cell.pin", title: "Pin cell: always in Claude's context (toggle)", run: (ctx) => toggleFlag(ctx, "pinned") },
  { id: "cell.hide", title: "Hide cell from Claude (toggle)", run: (ctx) => toggleFlag(ctx, "hidden") },
  {
    id: "cell.collapse",
    title: "Collapse or expand a question for Claude, or the outputs of a code cell (toggle)",
    keys: "o",
    run: (ctx) => {
      const cell = selected(ctx)?.cell;
      if (cell === undefined) return;
      // Code with no output has nothing to collapse. A cell that is collapsed always opens again.
      const has = cell.kind === "agent" || (cell.kind === "code" && cell.outputs.length > 0);
      if (has || flagsOf(cell).collapsed === true) toggleFlag(ctx, "collapsed");
    },
  },
  { id: "cell.fold", title: "Fold or unfold the section under a heading (toggle)", run: (ctx) => fold(ctx, null) },
  { id: "cell.fold-close", title: "Fold the section under a heading", keys: "←", run: (ctx) => fold(ctx, true) },
  { id: "cell.fold-open", title: "Unfold the section under a heading", keys: "→", run: (ctx) => fold(ctx, false) },
  { id: "cell.clear-outputs", title: "Clear cell outputs", run: withSelected((ctx, cell) => ctx.client.clearOutputs([cell.id])) },
  { id: "notebook.clear-outputs", title: "Clear all outputs", run: (ctx) => ctx.client.clearOutputs(codeCells(ctx)) },
  { id: "kernel.start", title: "Start kernel", run: (ctx) => ctx.client.kernel("start") },
  { id: "kernel.interrupt", title: "Interrupt kernel", keys: "i i", run: (ctx) => ctx.client.kernel("interrupt") },
  { id: "kernel.restart", title: "Restart kernel", keys: "0 0", run: (ctx) => ctx.client.kernel("restart") },
  { id: "kernel.shutdown", title: "Shut down the kernel", run: (ctx) => ctx.client.kernel("shutdown") },
  { id: "notebook.save", title: "Save notebook", keys: "⌘S", run: (ctx) => void ctx.client.save() },
  { id: "export.py", title: "Export as a Python script (.py)", run: (ctx) => runExport("py", ctx.state, ctx.client) },
  { id: "export.html", title: "Export as an HTML file", run: (ctx) => runExport("html", ctx.state, ctx.client) },
  { id: "export.pdf", title: "Export as PDF (print)", run: (ctx) => runExport("pdf", ctx.state, ctx.client) },
  { id: "claude.focus", title: "Ask Claude in the side panel", keys: "⌘K", run: (ctx) => ctx.focusComposer() },
  { id: "claude.interrupt", title: "Stop Claude", run: (ctx) => ctx.client.interruptAgent() },
  { id: "claude.new-chat", title: "Start a new chat with Claude", run: (ctx) => ctx.client.newChat() },
  {
    id: "claude.prompt",
    title: "Show or edit Claude's system prompt",
    run: (ctx) => ctx.actions.setPromptEditor(true),
  },
  { id: "claude.mode-read", title: "Claude may: read only", run: (ctx) => ctx.client.setMode("read") },
  { id: "claude.mode-ask", title: "Claude may: edit and run after asking", run: (ctx) => ctx.client.setMode("ask") },
  { id: "claude.mode-auto", title: "Claude may: edit and run without asking", run: (ctx) => ctx.client.setMode("auto") },
  { id: "view.find", title: "Find and replace in the cells", keys: "⌘F", run: (ctx) => ctx.openFind() },
  { id: "git.diff", title: "Show the changes against the last Git commit", run: (ctx) => ctx.showDiff() },
  { id: "view.panel", title: "Show or hide the Claude panel", run: (ctx) => ctx.setPanel(!ctx.ui.panel) },
  { id: "view.terminal", title: "Show or hide the terminal", keys: "⌘J", run: (ctx) => toggleDrawer(ctx, "terminal") },
  { id: "view.variables", title: "Show or hide the variables", keys: "⌘⇧I", run: (ctx) => toggleDrawer(ctx, "variables") },
  { id: "view.debugger", title: "Show or hide the debugger", run: (ctx) => toggleDrawer(ctx, "debugger") },
  ...DEBUG_COMMANDS,
  { id: "view.files", title: "Show or hide the files", keys: "⌘⇧E", run: (ctx) => toggleSidebar(ctx, "files") },
  { id: "view.outline", title: "Show or hide the outline", keys: "⌘⇧O", run: (ctx) => toggleSidebar(ctx, "outline") },
  { id: "view.git", title: "Show or hide Git: changes, stage, commit", keys: "⌘⇧G", run: (ctx) => toggleSidebar(ctx, "git") },
  { id: "view.theme", title: "Switch to the next theme", run: () => nextTheme() },
  ...THEMES.map((theme) => ({ id: `theme.${theme.id}`, title: `Theme: ${theme.name}`, run: () => setTheme(theme.id) })),
  { id: "view.palette", title: "Show all commands", keys: "⌘⇧P", run: (ctx) => ctx.actions.setPalette(true) },
];

const BY_ID = new Map(COMMANDS.map((command) => [command.id, command]));

export function commandById(id: string): Command {
  const command = BY_ID.get(id);
  if (command === undefined) throw new Error(`unknown command '${id}'`);
  return command;
}

export function execute(id: string, ctx: CommandContext): void {
  commandById(id).run(ctx);
}
