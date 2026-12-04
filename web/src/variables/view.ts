/** The Variables pane's logic, pure: what to ask the server to draw, and what the controls say. */

import type { KernelInfo, Variable, VarsView, VarsViewRequest } from "../protocol/types";

/** What the pane asks the server to draw: one variable, and which part of it. */
export type Ask = Omit<VarsViewRequest, "t" | "id" | "width">;

/** The limits of `width` in the protocol. */
const MIN_WIDTH = 20;
const MAX_WIDTH = 400;

/** A variable from its start: the first page and the first columns, in its own order. */
export function askFor(name: string): Ask {
  return { name, page: 0, offset: 0, sort: null, descending: false };
}

/** The ask that a drawing answers. The kernel moves a page or a column that is out of range, so the
 * next step is counted from the drawing, not from what was asked. */
export function askOf(view: VarsView): Ask {
  return { name: view.name, page: view.page, offset: view.offset, sort: view.sort, descending: view.descending };
}

export type Step = "page.prev" | "page.next" | "columns.prev" | "columns.next";

/** The ask one step further through the rows or the columns of a drawing. Null: there is no such step. */
export function stepped(view: VarsView, step: Step): Ask | null {
  const ask = askOf(view);
  switch (step) {
    case "page.prev":
      return view.page > 0 ? { ...ask, page: view.page - 1 } : null;
    case "page.next":
      return view.page + 1 < view.pages ? { ...ask, page: view.page + 1 } : null;
    case "columns.prev":
      // Back by as many columns as fit now: the window before may have held another number.
      return view.offset > 0 ? { ...ask, offset: Math.max(0, view.offset - Math.max(view.shown, 1)) } : null;
    case "columns.next":
      return view.offset + view.shown < view.column_count ? { ...ask, offset: view.offset + view.shown } : null;
  }
}

/** The ask for another order of the rows, from the first page. A newly chosen column starts ascending. */
export function sortedBy(view: VarsView, column: string | null): Ask {
  return { ...askOf(view), page: 0, sort: column, descending: false };
}

export function reversed(view: VarsView): Ask {
  return { ...askOf(view), page: 0, descending: !view.descending };
}

/** How many monospace characters fit a box. Null: the box or the character has no size yet. */
export function fitColumns(boxWidth: number, characterWidth: number): number | null {
  if (!(boxWidth > 0) || !(characterWidth > 0)) return null;
  return Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, Math.floor(boxWidth / characterWidth)));
}

/** Changes when the kernel's variables change in a way the list shows: the drawing is then asked again. */
export function variablesKey(variables: readonly Variable[]): string {
  return variables.map((variable) => [variable.name, variable.type, variable.shape ?? "", variable.summary].join("\u0000")).join("\n");
}

/** The one line shown in place of the list when there is nothing to list. Null: there are variables. */
export function emptyLine(kernel: KernelInfo, count: number): string | null {
  if (count > 0) return null;
  if (kernel.state === "off" || kernel.state === "dead") return "No kernel is running. Run a cell to start one.";
  if (kernel.state === "starting") return "The kernel is starting.";
  return "The kernel has no variables yet.";
}

export function pageLabel(view: VarsView): string {
  return `page ${view.page + 1} of ${view.pages}`;
}

export function columnsLabel(view: VarsView): string {
  return `columns ${view.offset + 1}–${view.offset + view.shown} of ${view.column_count}`;
}
