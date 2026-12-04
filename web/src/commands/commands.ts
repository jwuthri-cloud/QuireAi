/** Every action of the notebook, by id. The keyboard, the palette and the buttons all go through here. */

import { THEMES, nextTheme, setTheme } from "../lib/theme";
import type { UiActions, UiState } from "../notebook/ui";
import type { Cell, CellKind } from "../protocol/types";
import type { NotebookClient } from "../sync/client";
import { flagsOf } from "../sync/ops";
import type { NotebookState } from "../sync/reducer";

export interface CommandContext {
  client: NotebookClient;
  state: NotebookState;
  ui: UiState;
  actions: UiActions;
  setPanel(open: boolean): void;
  setTerminal(open: boolean): void;
  focusComposer(): void;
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

function insert(ctx: CommandContext, offset: 0 | 1, kind: CellKind, thenEdit: boolean): void {
  const at = selected(ctx);
  const index = at === null ? ctx.state.cells.length : at.index + offset;
  const id = ctx.client.insertCell(index, kind);
  if (thenEdit) ctx.actions.edit(id);
  else ctx.actions.select(id);
}

function move(ctx: CommandContext, step: -1 | 1): void {
  const at = selected(ctx);
  if (at === null) return;
  const index = at.index + step;
  if (index >= 0 && index < ctx.state.cells.length) ctx.client.moveCell(at.cell.id, index);
}

function step(ctx: CommandContext, by: -1 | 1): void {
  const at = selected(ctx);
  const next = ctx.state.cells[at === null ? 0 : at.index + by];
  if (next !== undefined) ctx.actions.select(next.id);
}

function toggleFlag(ctx: CommandContext, key: "pinned" | "hidden" | "collapsed"): void {
  const at = selected(ctx);
  if (at !== null) ctx.client.setFlag(at.cell.id, key, flagsOf(at.cell)[key] === true ? null : true);
}

function codeCells(ctx: CommandContext): string[] {
  return ctx.state.cells.filter((cell) => cell.kind === "code").map((cell) => cell.id);
}

/** Selects a cell this page just put into the notebook, if there is one. */
function selectNew(ctx: CommandContext, id: string | null): void {
  if (id !== null) ctx.actions.select(id);
}

function withSelected(action: (ctx: CommandContext, cell: Cell) => void): (ctx: CommandContext) => void {
  return (ctx) => {
    const at = selected(ctx);
    if (at !== null) action(ctx, at.cell);
  };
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
      const next = ctx.state.cells[at.index + 1];
      if (next !== undefined) ctx.actions.select(next.id);
      else ctx.actions.edit(ctx.client.insertCell(at.index + 1, "code"));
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
  { id: "cell.ask-below", title: "Ask Claude in a new cell below", keys: "c", run: (ctx) => insert(ctx, 1, "agent", true) },
  { id: "cell.delete", title: "Delete cell", keys: "d d", run: withSelected((ctx, cell) => ctx.client.deleteCell(cell.id)) },
  { id: "cell.cut", title: "Cut cell", keys: "x", run: withSelected((ctx, cell) => ctx.client.cutCell(cell.id)) },
  { id: "cell.copy", title: "Copy cell", keys: "⌘C", run: withSelected((ctx, cell) => ctx.client.copyCell(cell.id)) },
  {
    id: "cell.paste",
    title: "Paste cell below",
    keys: "v",
    run(ctx) {
      const at = selected(ctx);
      selectNew(ctx, ctx.client.pasteCell(at === null ? ctx.state.cells.length : at.index + 1));
    },
  },
  { id: "cell.undo-delete", title: "Put back the deleted cell", keys: "z", run: (ctx) => selectNew(ctx, ctx.client.undoDelete()) },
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
    title: "Collapse or expand a question for Claude (toggle)",
    keys: "o",
    run: (ctx) => {
      if (selected(ctx)?.cell.kind === "agent") toggleFlag(ctx, "collapsed");
    },
  },
  { id: "cell.clear-outputs", title: "Clear cell outputs", run: withSelected((ctx, cell) => ctx.client.clearOutputs([cell.id])) },
  { id: "notebook.clear-outputs", title: "Clear all outputs", run: (ctx) => ctx.client.clearOutputs(codeCells(ctx)) },
  { id: "kernel.start", title: "Start kernel", run: (ctx) => ctx.client.kernel("start") },
  { id: "kernel.interrupt", title: "Interrupt kernel", keys: "i i", run: (ctx) => ctx.client.kernel("interrupt") },
  { id: "kernel.restart", title: "Restart kernel", keys: "0 0", run: (ctx) => ctx.client.kernel("restart") },
  { id: "notebook.save", title: "Save notebook", keys: "⌘S", run: (ctx) => void ctx.client.save() },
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
  { id: "view.panel", title: "Show or hide the Claude panel", run: (ctx) => ctx.setPanel(!ctx.ui.panel) },
  { id: "view.terminal", title: "Show or hide the terminal", keys: "⌘J", run: (ctx) => ctx.setTerminal(!ctx.ui.terminal) },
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
