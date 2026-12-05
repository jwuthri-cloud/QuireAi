/** The debugger's commands and keys. They join the notebook's commands (commands/commands.ts). */

import type { Command, CommandContext } from "../commands/commands";
import { armOf, blockOf } from "../notebook/arms";
import type { KeyInput } from "../notebook/keyboard";
import type { Cell, DebugStep } from "../protocol/types";
import { toggled } from "./breakpoints";

/** Why the cell cannot run under the debugger, or null when it can. */
export function debugRefusal(cell: Cell, kernelReason: string | null): string | null {
  if (cell.kind !== "code") return "Only a code cell can run under the debugger.";
  if (armOf(cell) !== null || blockOf(cell) !== null) return "A cell of an arm cannot run under the debugger: keep the arm first.";
  if (kernelReason !== null) return `This kernel cannot debug: ${kernelReason}.`;
  return null;
}

function selectedCell(ctx: CommandContext): Cell | undefined {
  return ctx.state.cells.find((cell) => cell.id === ctx.ui.selected);
}

function debugCell(ctx: CommandContext): void {
  const cell = selectedCell(ctx);
  if (cell === undefined) return;
  const refusal = debugRefusal(cell, ctx.state.runtime.kernel.debugger);
  if (refusal !== null) {
    ctx.client.notify("error", refusal);
    return;
  }
  void ctx.client.debugCell(cell.id);
  ctx.setDrawer("debugger");
  ctx.actions.leaveEdit();
}

/** Sets or clears a breakpoint on the line of the cursor in the selected cell's editor. */
function toggleBreakpoint(ctx: CommandContext): void {
  const cell = selectedCell(ctx);
  const editor = cell === undefined ? undefined : ctx.client.editors.of(cell.id);
  if (cell === undefined || cell.kind !== "code" || editor === undefined) return;
  const line = editor.state.doc.lineAt(editor.state.selection.main.head).number;
  const lines = toggled(ctx.client.debug.breakpoints.get(cell.id), line);
  ctx.client.debug.setLines(cell.id, lines, editor.state.doc.toString());
}

function step(action: DebugStep): (ctx: CommandContext) => void {
  return (ctx) => {
    const session = ctx.state.runtime.debug;
    if (session !== null && (session.paused || action === "stop")) ctx.client.debug.step(action);
  };
}

export const DEBUG_COMMANDS: readonly Command[] = [
  { id: "cell.debug", title: "Debug cell", keys: "⌥⇧↵", run: debugCell },
  { id: "debug.breakpoint", title: "Set or clear a breakpoint on the cursor's line", keys: "F9", run: toggleBreakpoint },
  { id: "debug.continue", title: "Debugger: continue", keys: "F8", run: step("continue") },
  { id: "debug.next", title: "Debugger: step over", keys: "F10", run: step("next") },
  { id: "debug.step-in", title: "Debugger: step in", keys: "F11", run: step("stepIn") },
  { id: "debug.step-out", title: "Debugger: step out", keys: "⇧F11", run: step("stepOut") },
  { id: "debug.stop", title: "Debugger: stop the run", keys: "⇧F8", run: step("stop") },
];

/**
 * The debugger's keys. They work in edit mode too, so they are read before the other keys. The keys that
 * move the paused code are the page's only while a session runs; otherwise they stay the browser's.
 * Null: not one of them.
 */
export function debugKey(input: KeyInput, session: boolean): string | null {
  const command = debugCommandOf(input);
  return command === null || command === "cell.debug" || command === "debug.breakpoint" || session ? command : null;
}

function debugCommandOf(input: KeyInput): string | null {
  if (input.mod) return null;
  if (input.key === "Enter" && input.alt && input.shift) return "cell.debug";
  if (input.alt) return null;
  switch (input.key) {
    case "F8":
      return input.shift ? "debug.stop" : "debug.continue";
    case "F9":
      return input.shift ? null : "debug.breakpoint";
    case "F10":
      return input.shift ? null : "debug.next";
    case "F11":
      return input.shift ? "debug.step-out" : "debug.step-in";
    default:
      return null;
  }
}
